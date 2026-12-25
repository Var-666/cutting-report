from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from calendar import monthrange
from contextlib import nullcontext
from copy import deepcopy
from collections import OrderedDict
from threading import Lock
from time import monotonic, time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Literal, NamedTuple, TypeGuard
from zoneinfo import ZoneInfo

import httpx
from psycopg import Error as PostgresError

from app.config import Settings
from app.modules.reports.periods import recent_twelve_month_start
from app.core.operations_logging import data_quality, event
from app.database.coordination import CoordinationRepository
from app.modules.reports.cache_policy import report_refresh_seconds
from app.modules.reports.query_cache import QueryCache
from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshotRepository, fingerprint
from app.modules.reports.snapshots import ReportData, ReportSnapshotService, SnapshotPair
from app.database.mysql import MySqlSession
from app.database.mysql import MySqlUnavailable
from app.modules.welding.contracts import WeldingDailyWait, WeldingDailyWaitRow
from app.modules.welding.repository import CLOSING_JOB_METRICS, MONTHLY_JOB_METRICS, JobBreakdown, WeldingRepository, aggregate_sort_key
from app.modules.reports.repository import MetadataRepository, AnalysisIdentity
from app.models.domain import to_primitive
from app.modules.welding.models import ReportType, WeldingQuery, WELD_TYPES
from app.modules.reports.analysis.prompts import PROMPT_VERSION
from app.modules.reports.analysis.generation import AnalysisGeneration
from app.modules.reports.analysis.profiles import PROFILES, prepare_profile
from app.modules.reports.analysis.display_contract import build_analysis_display
from app.core.report_deadline import ReportOperationTimeout
from app.modules.reports.analysis.llm import (
    AnalysisCapacityError, AnalysisInputTooLarge, AnalysisOutputValidationError, LlmService, analysis_error_message, is_background_llm_work,
)
from app.modules.reports.analysis.execution import analysis_operation, analysis_prepared, current_analysis_id, observe_analysis_quality
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.modules.reports.closing_comparison import Totals, Window, closing_comparison, sum_closing_totals
from app.core.request_cancellation import SqlRequestCancelled


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.welding_service')
JOB_SNAPSHOT_LIMIT = 100_001
WORKPIECE_PAGE_JOB_BUDGET = 5_000
REPORT_TYPES: tuple[ReportType, ...] = ('daily', 'jobs', 'parts', 'equipment')
WELDING_PROMPT_VERSION = f'{PROMPT_VERSION}:scoped-evidence-v7'


class WorkpieceSnapshotChanged(RuntimeError):
    pass

WELDING_EVIDENCE = {
    **{metric.series_field: (fact_id, metric.label, metric.unit)
       for fact_id, metric in PROFILES["welding"].metrics},
    'invalid_time_rows': ('F005', '时间异常候选', '条'),
    'invalid_length_rows': ('F006', '长度异常候选', '条'),
    'invalid_duration_rows': ('F007', '用时异常候选', '条'),
    'invalid_serial_rows': ('F008', '无效流水号候选', '条'),
    'unverified_state_rows': ('F009', '状态含义待核实', '条'),
    'invalid_part_rows': ('F010', '工件记录异常候选', '条'),
}


PENDING_METRICS = {
    'completed_part_count': '工件完成状态及完成事件尚未确认',
    'arc_rate': '工件用时含义及统计范围待确认',
    'weld_rate': '工件累计长度与生产状态口径待确认',
    'additional_wrap_length_m': '包角附加长度与作业长度的包含关系待确认',
}


def is_report_type(kind: str) -> TypeGuard[ReportType]:
    return kind in REPORT_TYPES


class WeldingRow(NamedTuple):
    start: datetime | None
    end: datetime | None
    length: Decimal | None
    seconds: Decimal | None
    quality_reasons: list[str]
    impacts: list[str]
    other_lengths: dict[str, Decimal | None]


def number(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def source_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    return parsed if parsed.strftime('%Y-%m-%d %H:%M:%S') == value else None


def read_welding_row(row: dict, kind: str) -> WeldingRow:
    reasons: list[str] = []
    impacts: list[str] = []
    serial = str(row.get('serial_number') or '').strip()
    invalid_serial = not serial or serial.lower() in ('unknown', 'null')
    if invalid_serial:
        reasons.append('流水号无效')

    length = number(row.get('weld_lenght'))
    if kind == 'jobs' and (length is None or length <= 0):
        reasons.append('长度为空或非正')
        impacts.append('焊接长度')
        length = None
    duration = number(row.get('used_time'))
    seconds = duration
    if duration is None or duration < 0 or kind == 'jobs' and duration == 0:
        reasons.append('用时未记录或无效')
        impacts.append('焊接用时')
        seconds = None
    elif duration > 86400:
        reasons.append('用时超过24小时，需核查')
        impacts.append('焊接用时')
    if invalid_serial:
        impacts.append('焊接件数')

    other_lengths: dict[str, Decimal | None] = {}
    for source, target in [('theory_lenght', 'theoretical_length_m'), ('reality_lenght', 'actual_length_m'),
                           ('wrap_angle_lenght', 'additional_wrap_length_m')]:
        if source in row:
            value = number(row[source])
            if value is not None and value < 0:
                if source != 'wrap_angle_lenght':
                    reasons.append('理论或实际长度为负')
                value = None
            other_lengths[target] = value / 1000 if value is not None else None
    rates = (number(row.get(key)) for key in ('weld_rate', 'arc_rate'))
    if any(rate is not None and not 0 <= rate <= 1 for rate in rates):
        reasons.append('源表比率超出0至1，需核查')
    weld_duration = number(row.get('weld_used_time'))
    if weld_duration is not None and (weld_duration < 0 or duration is not None and weld_duration > duration):
        reasons.append('焊接用时与总用时关系异常')

    start = source_time(row.get('start_time'))
    end = source_time(row.get('end_time'))
    if start is None:
        reasons.append('开始时间无效')
    if end is None:
        reasons.append('结束时间无效')
    if start is None or end is None:
        impacts.append('作业起止记录')
    return WeldingRow(start=start, end=end, length=length / 1000 if length is not None else None,
                      seconds=seconds, quality_reasons=reasons, impacts=impacts, other_lengths=other_lengths)


def mapped_row(row: dict, kind: str) -> dict:
    values = read_welding_row(row, kind)
    result = {**row, **values.other_lengths, 'quality_reasons': values.quality_reasons}
    result['state_label'] = f'待确认（{row["state"]}）' if row.get('state') is not None else '待确认（空值）'
    if 'used_time' in row:
        result['working_hours'] = values.seconds / 3600 if values.seconds is not None else None
    if kind == 'jobs':
        code = row.get('weld_type')
        unknown_label = f'未知类型（{code}）'
        result['weld_type_label'] = WELD_TYPES.get(code, unknown_label) if code is not None else unknown_label
        result['weld_length_m'] = values.length
    return to_primitive(result)


def summary_values(row: dict) -> dict:
    result = to_primitive(row)
    for key in PENDING_METRICS:
        result[key] = None
    result['wrap_length_m'] = float(row['flat_wrap_length_m']) + float(row['vertical_wrap_length_m'])
    return result


_DATABASE_FIELD = re.compile(r'(?<![a-z0-9_])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![a-z0-9_])', re.IGNORECASE)


def _has_database_fields(result: dict) -> bool:
    return any(_DATABASE_FIELD.search(text) for key in ('overview', 'features', 'alerts', 'suggestions')
               if isinstance(text := result.get(key), str))


class WeldingService:
    def __init__(self, settings: Settings, repository: WeldingRepository, *, snapshots: ReportSnapshotRepository | None = None,
                 coordination: CoordinationRepository | None = None,
                 analyses: MetadataRepository | None = None) -> None:
        self.settings = settings
        self.repository = repository
        self.analysis_metadata = analyses
        self.coordination = coordination
        self.generation = AnalysisGeneration(settings, analyses)
        self._analyses = OrderedDict()
        self._analysis_lock = Lock()
        self._statistics = QueryCache[Any](limit=32)
        self.snapshot_service = ReportSnapshotService(self.settings, snapshots, coordination, unavailable_errors=(MySqlUnavailable,)) if snapshots else None
        self.report_provider = self

    @staticmethod
    def _analysis_scope(kind: ReportType, query: WeldingQuery) -> str:
        if kind == 'parts':
            query = query.model_copy(update={'part_state': query.part_state if query.part_state is not None else query.state, 'state': None})
        return fingerprint((kind, query.model_dump(mode='json', exclude={'page', 'page_size', 'sort_by', 'descending', 'group_by_project'})))

    def _ongoing(self, query: WeldingQuery) -> bool:
        return query.start <= datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date() <= query.end

    def _analysis_key(self, version: str, kind: ReportType, query: WeldingQuery) -> str:
        source = self.analysis_metadata.analysis_scope if self.analysis_metadata else (self.settings.device_id, self.settings.source_fingerprint)
        return fingerprint((source, self._analysis_scope(kind, query),
                            self.settings.llm_model, WELDING_PROMPT_VERSION, version, self._ongoing(query)))

    def cached_analysis(self, version: str, *, kind: ReportType | None = None, query: WeldingQuery | None = None,
                        historical: bool = False):
        key = self._analysis_key(version, kind, query) if kind is not None and query is not None else version
        if self.analysis_metadata is None or kind is None or query is None:
            with self._analysis_lock:
                value = self._analyses.get(key)
                return deepcopy(value[1]) if value and monotonic() - value[0] < 300 else None
        label = f'{query.start} 至 {query.end}'
        cached = self.analysis_metadata.get_analysis(key, report_type=f'welding_{kind}', report_date=label, data_version=version)
        if cached and cached.get('status') == 'success' and cached.get('mode') == 'model' and not _has_database_fields(cached):
            return {**cached, 'cached': True}
        if historical:
            cached = self.analysis_metadata.get_reusable_analysis(self._analysis_scope(kind, query))
            if cached and not _has_database_fields(cached):
                return {**cached, 'cached': True,
                    'cache_note': '沿用同一焊接报表范围的历史成功分析；分析依据为原生成时的数据，请结合本次报表核对。'}
        return None

    def remember_analysis(self, version: str, result) -> None:
        with self._analysis_lock:
            self._analyses[version] = (monotonic(), result)
            self._analyses.move_to_end(version)
            while len(self._analyses) > 16:
                self._analyses.popitem(last=False)

    def analyze_report(self, kind: ReportType, query: WeldingQuery, report: dict, expected_version: str, *, force: bool = False):
        version = report['data_version']
        if version != expected_version:
            event(logger, logging.INFO, '焊接报表版本已变化，分析请求需要刷新数据', error_code='ANALYSIS_REPORT_VERSION_CHANGED',
                  line_id=self.settings.device_id, stage=f'welding_{kind}')
            raise AnalysisDataVersionMismatch('报表数据已更新，请刷新后重新生成分析')
        if not force:
            cached = self.cached_analysis(version, kind=kind, query=query)
            if cached is not None:
                return cached

        def observe_quality(*, verified, analysis_id=None):
            observe_analysis_quality(self.settings, f'welding_{kind}', query.start.isoformat(), query.end.isoformat(),
                                     self._analysis_scope(kind, query), version, verified=verified, analysis_id=analysis_id)

        try:
            if not self.settings.llm_enabled:
                raise AnalysisUnavailableError('智能分析模型尚未启用')
            meta = report['meta']
            values = {**report['summary'], **meta.get('quality', {})}
            for key in WELDING_EVIDENCE.keys() & values.keys():
                value = values[key]
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    values[key] = None
            evidence = {key: {'id': fact_id, 'display_label': label, 'unit': unit}
                        for key, (fact_id, label, unit) in WELDING_EVIDENCE.items()
                        if values.get(key) is not None}
            scope = query.model_dump(mode='json', exclude={'page', 'page_size', 'sort_by', 'descending'})
            if kind == 'parts':
                scope['part_state'] = query.part_state if query.part_state is not None else query.state
                scope['state'] = None
            analysis_meta = {key: meta[key] for key in ('timezone', 'quality', 'notices', 'unlinked_part_count', 'ambiguous_part_count') if key in meta}
            analysis_meta['pending_metrics'] = list(meta.get('pending_metrics', {}).values())
            context = {'report_date': f'{query.start} 至 {query.end}',
                'facts': [{'label': key, 'value': value, **evidence.get(key, {})} for key, value in values.items()],
                'tables': [{'name': '已应用查询范围', 'rows': [scope]},
                           {'name': '按日汇总', 'rows': report['daily']}, {'name': '设备机器人工位', 'rows': report['equipment']},
                           {'name': '统计口径和数据质量', 'rows': [analysis_meta]}]}
            types = {"平焊": "flat_length_m", "立焊": "vertical_length_m",
                     "平焊包角": "flat_wrap_length_m", "立焊包角": "vertical_wrap_length_m"}
            lengths = [(values[key], label) for label, key in types.items() if values.get(key)]
            composition = []
            if lengths and values["weld_length_m"]:
                meters, label = max(lengths)
                composition.append(f"{label} {meters:,.1f} 米，占有效焊接长度的 {meters / values['weld_length_m']:.1%}。")
            if values.get("output_per_hour") is not None:
                composition.append(f"长度与用时均有效的作业每小时焊接 {values['output_per_hour']:,.1f} 米。")
            if composition:
                context["composition"] = "".join(composition)
                context["facts"].append(dict(label="工艺构成与单位产出", value=context["composition"]))
            prepare_profile("welding", context)
            cache_key = self._analysis_key(version, kind, query)
            with analysis_operation(self.settings, 'welding', context['report_date'], background=is_background_llm_work()):
                analysis_prepared()
                with self.generation.run(cache_key) as shared:
                    if not force or shared:
                        cached = self.cached_analysis(version, kind=kind, query=query)
                        if cached is not None:
                            return cached
                    analysis_id = current_analysis_id()
                    try:
                        result = LlmService(self.settings, self.analysis_metadata.database if self.analysis_metadata else None).analyze_context('welding', context)
                    except AnalysisOutputValidationError:
                        observe_quality(verified=False)
                        raise
                    if result.status != 'success' or result.mode != 'model':
                        observe_quality(verified=False)
                        raise AnalysisUnavailableError('模型未返回成功分析')
                    result.data_version = version
                    source = [self.settings.device_name, context['report_date']]
                    for key, label in (('device_no', '设备'), ('robot_no', '机器人'), ('project_no', '工程'),
                                       ('section_no', '分段'), ('part_no', '工件'), ('serial_number', '流水号'),
                                       ('weld_type', '焊接类型'), ('state', '作业状态'), ('part_state', '工件状态')):
                        if scope[key] is not None and scope[key] != '':
                            source.append(f'{label} {scope[key]}')
                    if scope['anomalies_only']:
                        source.append('仅异常候选')
                    result.facts = [{'id': fact['id'], 'label': fact['display_label'], 'value': fact['value'],
                                     'unit': fact['unit'], 'source': ' · '.join(source)}
                                    for fact in context['facts'] if 'id' in fact]
                    context["scope"] = dict(report_type=f"welding_{kind}", device_id=self.settings.device_id,
                        line_name=self.settings.device_name, period_start=query.start.isoformat(), period_end=query.end.isoformat(),
                        period_mode="day" if query.start == query.end else "range",
                        ongoing=self._ongoing(query))
                    context["data_quality"] = analysis_meta.get("notices", [])
                    context["metric_values"] = {fact["id"]: fact["value"] for fact in result.facts}
                    result.display = build_analysis_display(result, report_type="welding", context=context)
                    result.generated_at = datetime.now(ZoneInfo(self.settings.weld_db_timezone)).isoformat(timespec='seconds')
                    result.cached = False
                    if self.analysis_metadata is not None:
                        self.analysis_metadata.save_analysis(
                            AnalysisIdentity(
                                cache_key=cache_key,
                                report_type=f'welding_{kind}',
                                report_date=context['report_date'],
                                input_hash=fingerprint(context),
                                data_version=version,
                                model_name=self.settings.llm_model,
                                prompt_version=WELDING_PROMPT_VERSION,
                                reuse_key=self._analysis_scope(kind, query),
                            ),
                            status='success',
                            mode='model',
                            result=to_primitive(result),
                            generated_at=result.generated_at,
                        )
                    else:
                        self.remember_analysis(cache_key, {**to_primitive(result), 'cached': True})
                    observe_quality(verified=True, analysis_id=analysis_id)
                    return result
        except SqlRequestCancelled:
            raise
        except (AnalysisUnavailableError, ReportOperationTimeout, AnalysisInputTooLarge, AnalysisOutputValidationError, AnalysisCapacityError,
                httpx.HTTPError, PostgresError, OSError) as exc:
            cached = self.cached_analysis(version, kind=kind, query=query, historical=True)
            if cached:
                return cached
            message = str(exc) if isinstance(exc, AnalysisUnavailableError) else analysis_error_message(exc)
            logger.warning('welding analysis failed: line=%s type=%s start=%s end=%s error_type=%s reason=%s',
                self.settings.device_id, kind, query.start, query.end, type(exc).__name__,
                str(exc) if isinstance(exc, AnalysisOutputValidationError) else message)
            raise AnalysisUnavailableError(message) from None


    def _closing_comparison(self, session: MySqlSession, kind: ReportType, query: WeldingQuery, reference_at: datetime) -> list[dict]:
        def bounds(start: datetime, end: datetime) -> tuple[str, str]:
            return start.strftime('%Y-%m-%d %H:%M:%S'), end.strftime('%Y-%m-%d %H:%M:%S')

        def load(windows: tuple[Window, ...]) -> dict[Window, Totals]:
            if kind == 'parts':
                return {window: {'part_row_count': self.repository.closing_part_count(session, query, bounds(*window))}
                        for window in windows}
            rows = self.repository.closing_job_totals(session, query, bounds(
                min(start for start, _ in windows), max(end for _, end in windows)
            ))
            buckets = {datetime.fromisoformat(str(row['bucket_start'])).replace(tzinfo=windows[0][0].tzinfo): {
                'job_count': int(row['job_count']),
                'weld_length_m': Decimal(str(row['weld_length_m'])),
                'working_hours': Decimal(str(row['working_hours'])),
            } for row in rows}
            return {window: sum_closing_totals(window, buckets, CLOSING_JOB_METRICS) for window in windows}

        return closing_comparison(query.start, query.end, reference_at, self.settings.weld_db_timezone, load)

    def report(self, kind: ReportType, query: WeldingQuery, *, force: bool = False, dashboard: bool = False,
               include_monthly: bool = False, workpiece_page: bool = False) -> dict:
        return self._read_report(kind, query, mode='query', force=force, dashboard=dashboard,
                                 include_monthly=include_monthly, workpiece_page=workpiece_page)

    def read_for_export(self, kind: ReportType, query: WeldingQuery, *, row_limit: int,
                        include_closing_comparison: bool = False) -> dict:
        return self._read_report(kind, query, mode='export', row_limit=row_limit,
                                 include_closing_comparison=include_closing_comparison)

    def daily_wait(self, selected: date, device_no: int | None, *, force: bool = False) -> WeldingDailyWait:
        if selected > datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date():
            return WeldingDailyWait(production_date=selected, rows=[])
        if self.snapshot_service is None:
            return self._load_daily_wait(selected, device_no)
        query = WeldingQuery(start=selected, end=selected, device_no=device_no)
        data = self.fetch_summary('page:daily-wait', query, force=force)
        return WeldingDailyWait.model_validate({**data.payload, 'meta': {'report_data': data.meta}})

    def _load_daily_wait(self, selected: date, device_no: int | None) -> WeldingDailyWait:
        timezone = ZoneInfo(self.settings.weld_db_timezone)
        repo = self.repository
        cutoffs: dict[int, str] = {}
        updated_at: dict[int, datetime] = {}
        with repo.client.snapshot() as session:
            readings = repo.daily_power(session, selected, device_no)
            now = datetime.now(timezone)
            for device, reading in readings.items():
                source_time = reading.get('strUpdateTime') or ''
                try:
                    local_time = datetime.strptime(source_time, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone)
                except ValueError:
                    continue
                if local_time.date() == selected and local_time <= now:
                    cutoffs[device] = local_time.strftime('%Y-%m-%d %H:%M:%S')
                    updated_at[device] = local_time
            totals = repo.daily_device_welding(session, selected, cutoffs)

        rows = []
        for device, reading in sorted(readings.items()):
            power = number(reading.get('dTime'))
            if power is not None and not 0 <= power <= 86400:
                power = None
            welding = None
            if device in cutoffs:
                total = totals.get(device)
                if total is None:
                    welding = Decimal(0)
                elif not total['invalid_durations']:
                    welding = number(total['seconds'])
            waiting = power - welding if power is not None and welding is not None and power >= welding else None
            rows.append(WeldingDailyWaitRow(device_no=device, data_as_of=updated_at.get(device),
                power_on_hours=float(power / 3600) if power is not None else None,
                welding_hours=float(welding / 3600) if welding is not None else None,
                waiting_hours=float(waiting / 3600) if waiting is not None else None))
        return WeldingDailyWait(production_date=selected, rows=rows)

    def _read_report(self, kind: ReportType, query: WeldingQuery, *, mode: Literal['query', 'snapshot', 'export'],
                     row_limit: int | None = None, force: bool = False, dashboard: bool = False,
                     include_closing_comparison: bool = False, include_monthly: bool = False,
                     workpiece_page: bool = False, shared_session: MySqlSession | None = None) -> dict:
        started = monotonic()
        repo = self.repository
        if kind == 'parts':
            query = query.model_copy(update={'part_state': query.part_state if query.part_state is not None else query.state, 'state': None})
        grouped = kind == 'daily' and query.group_by_project
        statistics = self.fetch_summary(kind, query, force=force) if mode == 'query' and self.snapshot_service and not workpiece_page else None
        today_summary = None
        if statistics is not None and dashboard:
            today = datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date()
            today_query = query.model_copy(update={'start': today, 'end': today})
            today_data = statistics if query.start == today == query.end else self.fetch_summary('daily', today_query, force=force)
            today_summary = today_data.payload['common'][0]
            statistics.meta['today_data_as_of'] = today_data.meta['data_as_of']
            statistics.meta['stale'] |= today_data.meta['stale']
            statistics.meta['refreshing'] |= today_data.meta['refreshing']
        needs_session = statistics is None or grouped or kind in ('jobs', 'parts')
        scope = repo.client.snapshot() if needs_session and shared_session is None else nullcontext(shared_session)
        comparison = None
        workpiece_jobs = None
        page_groups = None
        with scope as session:
            if statistics is not None:
                common = statistics.payload['common']
                info = statistics.payload['info']
                projects, speeds, totals = statistics.payload['reports'][kind]
            else:
                assert session is not None
                if mode == 'snapshot':
                    info = self._cached_statistics(('source-info', self.source_identity()),
                        lambda: {**repo.source_info(session), 'sampled_at': datetime.now(ZoneInfo(self.settings.weld_db_timezone)).isoformat()},
                        ttl=report_refresh_seconds(self.settings))
                else:
                    info = repo.source_info(session)
                if workpiece_page or (kind == 'jobs' and mode != 'query'):
                    breakdown: JobBreakdown = 'workpieces' if workpiece_page else 'jobs' if include_monthly else 'speeds'
                    common, page_groups = self._load_statistics(session, query, breakdown=breakdown)
                    projects, speeds, totals = [], page_groups['speeds'], {}
                else:
                    filters = query.model_dump(mode='json', exclude={'page', 'page_size', 'sort_by', 'descending'})
                    key = json.dumps({'filters': filters, 'source': to_primitive(info)}, sort_keys=True)
                    use_cache = mode == 'query' and not force and any(value is not None for value in info['updated_at'].values())
                    common = self._cached_statistics(('common', key), lambda: self._load_statistics(session, query)[0], use_cache=use_cache)
                    projects, speeds, totals = self._cached_statistics((kind, key), lambda: self._report_statistics(session, kind, query), use_cache=use_cache)
            summary, daily, equipment, devices, association = common
            limits = {}
            if len(equipment) > 10000:
                if kind == 'equipment' and mode == 'export':
                    raise ValueError('机器人工位超过 10000 组，请缩小筛选范围后导出')
                equipment = equipment[:10000]
                limits['equipment_groups'] = '机器人工位明细最多展示 10000 组，请缩小筛选范围查看完整明细。'
            if len(devices) > 1000:
                devices = devices[:1000]
                limits['device_distribution'] = '设备分布仅展示按设备编号排列的前 1000 台。'
            if info.get('devices_truncated'):
                limits['device_directory'] = '设备目录超过 1000 台，请直接按设备编号筛选。'
            summary.update(totals)
            if dashboard and statistics is None:
                assert session is not None
                today = datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date()
                today_summary = summary_values(repo.summary(session, query.model_copy(update={'start': today, 'end': today})))
            if workpiece_page:
                assert session is not None and page_groups is not None
                raw = page_groups['workpieces']
                total = int(raw[0].get('workpiece_total', summary['involved_part_count'])) if raw else int(summary['involved_part_count'])
                if mode == 'snapshot':
                    counts: dict[str, int] = {}
                    for row in raw:
                        serial = row['serial_number']
                        counts[serial] = max(counts.get(serial, 0), int(row.pop('source_job_count', row['job_count'])))
                    workpiece_jobs = self._load_workpiece_jobs(session, query, counts)
                for row in raw:
                    row.pop('source_job_count', None)
                    row.pop('workpiece_total', None)
            elif kind == 'jobs':
                assert session is not None
                raw, total = repo.jobs(session, query, limit=row_limit,
                                       total=None if statistics is not None else summary['source_rows'])
            elif kind == 'parts':
                assert session is not None
                raw, total = repo.parts(session, query, limit=row_limit, total=None if statistics is not None else summary['part_row_count'])
            elif grouped:
                assert session is not None
                raw, total = repo.daily_by_project(session, query, limit=row_limit)
            else:
                raw, total = self._aggregate_rows(kind, query, daily, equipment, row_limit)
            rows = ([mapped_row(row, kind) for row in raw] if kind in ('parts', 'jobs') and not workpiece_page
                    else to_primitive(raw))
            monthly = None
            project_output = None
            if include_monthly:
                assert session is not None
                monthly = self._monthly_statistics(session, query, summary,
                                                   rows=page_groups['monthly'] if page_groups is not None else None)
                if page_groups is not None:
                    project_output = page_groups['projects']
                else:
                    project_output = repo.project_output(session, query) if summary['job_count'] else []
            if include_closing_comparison and row_limit is not None and total < row_limit:
                assert session is not None
                comparison = self._closing_comparison(session, kind, query, datetime.now(ZoneInfo(self.settings.weld_db_timezone)))
        meta = {
            'line_key': self.settings.device_id, 'analysis_enabled': self.settings.llm_enabled, 'timezone': self.settings.weld_db_timezone,
            'calculated_at': datetime.now(ZoneInfo(self.settings.weld_db_timezone)).isoformat(),
            'data_updated_at': to_primitive(info['updated_at']), 'devices': info['devices'],
            'units': {'length': 'm', 'working_hours': 'h', 'speed': 'mm/min', 'output_per_hour': 'm/h'},
            'pending_metrics': {**PENDING_METRICS, **limits},
            'quality': {key: summary[key] for key in ('invalid_time_rows', 'invalid_serial_rows', 'invalid_length_rows', 'invalid_duration_rows', 'unverified_state_rows')},
            'unlinked_part_count': association['unlinked'], 'ambiguous_part_count': association['ambiguous'],
            'notices': ['按作业结束时间计入生产日；作业统计包含所有已记录状态，状态业务含义待确认。',
                        '工件字段为累计值，不能当作所选区间新增产出；机器人编号按作业表统计，跨表映射待核实。',
                        '各异常原因可重叠；结束时间无效的作业不计入作业次数、长度和用时汇总。',
                        '速度分布使用源表记录，不代表整线实测平均速度。', *limits.values()],
        }
        if kind == 'parts' and summary.get('ambiguous_part_rows'):
            meta['pending_metrics']['part_actual_length_m'] = '工件流水号存在多条归属，累计总长度暂待核实'
        if kind == 'parts':
            meta['quality']['invalid_part_rows'] = summary['invalid_part_rows']
            meta['notices'].append(f'当前涉及工件中有{summary["invalid_part_rows"]}条比率或耗时关系异常候选；原始明细保留，不据此判定质量。')
        meta['notices'].append('项目图仅包含流水号归属唯一且有有效区间作业的工件；歧义关联不自动合并。')
        if info.get('sampled_at'):
            meta['source_info_as_of'] = info['sampled_at']
            meta['notices'].append('源表最新更新时间和设备目录按后台刷新间隔采样；业务统计仍按本次源事务计算。')
        if association['ambiguous']:
            meta['notices'].append(f'当前有{association["ambiguous"]}个参与流水号存在多条工件归属，相关累计指标及下钻需核实。')
        payload = to_primitive({'report_type': kind, 'query': query.model_dump(mode='json'), 'summary': summary,
                                'daily': daily, 'equipment': equipment, 'device_distribution': devices,
                                'today': today_summary, 'projects': projects[:100],
                                'projects_truncated': len(projects) > 100, 'speed_distribution': speeds,
                                'total': total, 'meta': meta})
        payload['items'] = rows
        payload['data_version'] = self.version(payload)
        if workpiece_jobs is not None:
            payload['workpiece_jobs'] = workpiece_jobs
            payload['workpiece_jobs_limited'] = len(workpiece_jobs) < len({row['serial_number'] for row in rows})
        if monthly is not None:
            payload['monthly'] = to_primitive(monthly)
            payload['project_output'] = to_primitive(project_output)
        if comparison is not None:
            payload['closing_comparison'] = comparison
        if statistics is not None:
            payload['meta']['calculated_at'] = statistics.meta['refreshed_at']
            payload['meta']['report_data'] = {**statistics.meta, 'report_type': kind, 'data_version': payload['data_version'],
                'details_source': 'database' if kind in ('jobs', 'parts') else statistics.meta['source']}
        logger.info('welding report built line=%s report_type=%s start=%s end=%s live=%s export=%s elapsed_ms=%d',
                    self.settings.device_id, 'dashboard' if dashboard else kind, query.start, query.end,
                    mode == 'snapshot', mode == 'export', round((monotonic() - started) * 1000))
        return payload

    report_types = (*REPORT_TYPES, 'dashboard')

    def source_identity(self) -> str:
        return fingerprint((self.settings.device_id, self.settings.source_fingerprint,
                            self.settings.weld_db_timezone, self.repository.device_nos))

    @staticmethod
    def snapshot_eligible(query: WeldingQuery) -> bool:
        excluded = {'page', 'page_size', 'sort_by', 'descending'}
        return query.model_dump(exclude=excluded) == WeldingQuery(start=query.start, end=query.end).model_dump(exclude=excluded)

    def _snapshot_key(self, query: WeldingQuery, report_type: str = 'statistics') -> ReportKey:
        if report_type == 'page:equipment' or (report_type == 'page:daily' and not query.group_by_project):
            # Both views already contain every daily/equipment group, not raw job/part details.
            query = self._aggregate_query(query)
            report_type = 'page:daily'
        if report_type == 'dashboard':
            query = query.model_copy(update={'page': 1, 'page_size': 10, 'sort_by': 'time', 'descending': True})
        page = report_type == 'dashboard' or report_type.startswith('page:')
        excluded = {'start', 'end'}
        if not page or report_type == 'page:jobs':
            excluded.update(('page', 'page_size', 'sort_by', 'descending'))
        if not query.group_by_project:
            excluded.add('group_by_project')
        filters = {'device_no': query.device_no} if report_type == 'page:daily-wait' else query.model_dump(mode='json', exclude=excluded)
        schema_version = {'page:jobs': 7, 'dashboard': 4, 'page:daily': 4, 'page:workpieces': 6}.get(report_type, 3)
        return ReportKey(self.settings.device_id, 'statistics' if not page and self.snapshot_eligible(query) else report_type,
                         query.start.isoformat(), query.end.isoformat(), filters, self.source_identity(), schema_version)

    def _load_statistics_snapshot(self, query: WeldingQuery, report_type: str) -> dict:
        with self.repository.client.snapshot() as session:
            info = self.repository.source_info(session)
            kinds = REPORT_TYPES if self.snapshot_eligible(query) else (report_type,)
            common, groups = self._load_statistics(session, query, breakdown='speeds' if 'jobs' in kinds else None)
            reports = {kind: ([], groups['speeds'], {}) if kind == 'jobs' else self._report_statistics(session, kind, query)
                       for kind in kinds}
        return to_primitive({'common': common, 'info': info, 'reports': reports})

    def _load_job_snapshot(self, query: WeldingQuery, *, workpieces: bool, background: bool) -> dict | SnapshotPair:
        jobs = self._aggregate_query(query)
        pieces = query if workpieces else jobs.model_copy(update={'page_size': 10})
        if background and self.coordination is not None:
            other = self._snapshot_key(jobs, 'page:jobs') if workpieces else self._snapshot_key(pieces, 'page:workpieces')
            active, failed = self.coordination.snapshot_refresh_status(other.line_id, ReportSnapshotService.task_payload(other))
            if active and not failed:
                # Both queued views use the same filters. Keep all rows and totals in one MySQL snapshot.
                with self.repository.client.snapshot() as session:
                    page = self._read_report('jobs', pieces, mode='snapshot', include_monthly=True,
                                             workpiece_page=True, shared_session=session)
                    rows, total = self.repository.jobs(session, jobs, limit=JOB_SNAPSHOT_LIMIT,
                                                       total=page['summary']['source_rows'])
                details = {key: value for key, value in page.items()
                           if key not in ('workpiece_jobs', 'workpiece_jobs_limited')}
                details.update(query=jobs.model_dump(mode='json'), total=total,
                               items=[mapped_row(row, 'jobs') for row in rows])
                return SnapshotPair(page, other, details) if workpieces else SnapshotPair(details, other, page)
        return self._read_report('jobs', pieces if workpieces else jobs, mode='snapshot', include_monthly=True,
                                 workpiece_page=workpieces, row_limit=None if workpieces else JOB_SNAPSHOT_LIMIT)

    def fetch_summary(self, report_type: str, query: WeldingQuery | dict[str, Any], *, force: bool = False,
                      requested_at: float | None = None) -> ReportData[dict]:
        page_kind = report_type.removeprefix('page:') if report_type.startswith('page:') else None
        if report_type not in (*self.report_types, 'statistics') and page_kind not in ('daily', 'jobs', 'parts', 'equipment', 'monthly', 'jobs-overflow', 'workpieces', 'daily-wait'):
            raise ValueError('焊接报表类型不支持')
        if not isinstance(query, WeldingQuery):
            query = WeldingQuery.model_validate(query)
        if report_type == 'dashboard':
            query = query.model_copy(update={'page': 1, 'page_size': 10, 'sort_by': 'time', 'descending': True})
        if self.snapshot_service is None:
            raise ValueError('当前查询不支持统计快照')
        shared_aggregate = page_kind == 'equipment' or (page_kind == 'daily' and not query.group_by_project)
        if report_type == 'dashboard':
            load = lambda: self._read_report('jobs', query, mode='snapshot', dashboard=True)
        elif page_kind == 'monthly':
            load = lambda: self._load_monthly_page(query)
        elif page_kind == 'daily-wait':
            # 快照只存原始时长，读取新旧快照时统一派生稼动率和汇总。
            load = lambda: self._load_daily_wait(query.end, query.device_no).model_dump(
                mode='json', exclude_unset=True, round_trip=True)
        elif page_kind in ('jobs', 'workpieces'):
            load = lambda: self._load_job_snapshot(query, workpieces=page_kind == 'workpieces',
                                                   background=requested_at is not None)
        elif page_kind == 'jobs-overflow':
            load = lambda: self._read_report('jobs', query, mode='snapshot', include_monthly=True)
        elif shared_aggregate:
            load = lambda: self._read_report('daily', self._aggregate_query(query), mode='snapshot')
        elif page_kind is not None and is_report_type(page_kind):
            load = lambda: self._read_report(page_kind, query, mode='snapshot')
        else:
            load = lambda: self._load_statistics_snapshot(query, report_type)
        project = None
        if page_kind == 'jobs':
            project = lambda payload: self._job_page(payload, query, include_rows=requested_at is None)
        elif page_kind == 'workpieces':
            project = lambda payload: {key: value for key, value in payload.items() if key != 'workpiece_jobs'}
        data = self.snapshot_service.read(self._snapshot_key(query, report_type), load,
                                          force=force, requested_at=requested_at, project=project,
                                          background=requested_at is not None, background_only=report_type == 'dashboard' or page_kind is not None)
        if page_kind == 'jobs' and requested_at is None and data.payload['total'] >= JOB_SNAPSHOT_LIMIT:
            return self.fetch_summary('page:jobs-overflow', query, force=force)
        if shared_aggregate and page_kind is not None:
            payload = data.payload
            payload['report_type'] = page_kind
            payload['query'] = query.model_dump(mode='json')
            payload['items'], payload['total'] = self._aggregate_rows(page_kind, query, payload['daily'], payload['equipment'])
            data.meta['report_type'] = report_type
        return data

    @staticmethod
    def _job_page(payload: dict, query: WeldingQuery, *, include_rows: bool) -> dict:
        if not include_rows:
            return {'summary': payload['summary'], 'data_version': payload['data_version']}
        rows = payload['items']
        if query.sort_by != 'time' or not query.descending:
            column = {'time': 'end_time', 'length': 'weld_lenght', 'id': 'id'}[query.sort_by]
            def sort_key(row: dict) -> tuple:
                value = row[column]
                return value is not None, value, row['id']
            rows = sorted(rows, key=sort_key, reverse=query.descending)
        offset = (query.page - 1) * query.page_size
        return {**payload, 'items': rows[offset:offset + query.page_size], 'query': query.model_dump(mode='json')}

    @staticmethod
    def _aggregate_query(query: WeldingQuery) -> WeldingQuery:
        defaults = WeldingQuery(start=query.start, end=query.end)
        return query.model_copy(update=defaults.model_dump(include={'page', 'page_size', 'sort_by', 'descending'}))

    @staticmethod
    def _aggregate_rows(kind: str, query: WeldingQuery, daily: list[dict], equipment: list[dict], limit: int | None = None) -> tuple[list[dict], int]:
        rows = daily if kind == 'daily' else equipment
        column = {'time': 'production_date' if kind == 'daily' else 'device_no',
                  'length': 'weld_length_m', 'id': 'production_date' if kind == 'daily' else 'device_no'}[query.sort_by]
        keys = (column, 'production_date') if kind == 'daily' else (column, 'device_no', 'robot_no')
        rows = sorted(rows, key=lambda row: aggregate_sort_key(row, keys), reverse=query.descending)
        total = len(rows)
        return (rows[:limit] if limit is not None else rows[(query.page - 1) * query.page_size:query.page * query.page_size]), total

    def refresh_summary(self, report_type: str, query: dict, *, requested_at: float | None = None) -> None:
        # Upgrade queues can still contain aggregate packs that no page reads anymore.
        if requested_at is not None and report_type in ('statistics', 'daily', 'jobs', 'parts', 'equipment'):
            logger.info('skipping superseded welding statistics refresh: report_type=%s', report_type)
            return
        if (report_type == 'dashboard' or report_type.startswith('page:')) and requested_at is None:
            requested_at = time()
        values = WeldingQuery.model_validate(query)
        data = self.fetch_summary(report_type, values, force=True, requested_at=requested_at)
        if (report_type == 'page:jobs' and self.settings.llm_enabled and self.coordination is not None
                and values.start == values.end == datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date()
                and self.snapshot_eligible(values) and data.payload['summary']['job_count']
                and self.cached_analysis(data.payload['data_version'], kind='jobs', query=values) is None):
            self.coordination.enqueue('analysis_welding', self.settings.device_id,
                                      {'date': values.start.isoformat(), 'source_fingerprint': self.settings.source_fingerprint})

    def refresh_analysis(self, selected: date) -> None:
        if not self.settings.llm_enabled:
            return
        query = WeldingQuery(start=selected, end=selected)
        report = self.page('jobs', query)
        if report['summary']['job_count']:
            self.analyze_report('jobs', query, report, report['data_version'])

    def refresh_plan(self) -> list[tuple[dict, int]]:
        if not self.settings.weld_enabled or self.snapshot_service is None:
            return []
        today = datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date()
        homepage = WeldingQuery(start=today - timedelta(days=6), end=today, page_size=10)
        month = datetime.now(ZoneInfo(self.settings.timezone)).date().replace(day=1)
        overview = WeldingQuery(start=month, end=month.replace(day=monthrange(month.year, month.month)[1]), page_size=10)
        today_page = WeldingQuery(start=today, end=today, page_size=10)
        queries = [(homepage, 'dashboard'), (overview, 'page:daily'),
                   (today_page, 'page:workpieces'), (today_page, 'page:jobs'),
                   (self.monthly_query(today_page), 'page:monthly'), (today_page, 'page:daily-wait')]
        return [(self.snapshot_service.task_payload(self._snapshot_key(query, kind)),
                 report_refresh_seconds(self.settings)) for query, kind in queries]

    def _cached_statistics(self, key: tuple[str, str], load: Callable[[], Any], *, use_cache: bool = True, ttl: float = 30) -> Any:
        if not use_cache:
            return load()
        # shortcut: source MAX(update_date) is a watermark, not CDC; expire after 30s until a reliable source revision exists.
        scoped_key = (self.settings.device_id, self.source_identity(), *key)
        return deepcopy(self._statistics.read(scoped_key, load, ttl=ttl))

    def _load_statistics(
        self, session: MySqlSession, query: WeldingQuery, *, breakdown: JobBreakdown | None = None,
    ) -> tuple[tuple[dict, list[dict], list[dict], list[dict], dict], dict[str, list[dict]]]:
        started = monotonic()
        groups = self.repository.statistics(session, query, breakdown=breakdown)
        summary, association = groups['summary'][0], groups['association'][0]
        daily, equipment, devices = groups['daily'], groups['equipment'], groups['devices']
        daily_count = sum(row['job_count'] for row in daily)
        equipment_count = sum(row['job_count'] for row in equipment)
        total = summary['job_count']
        invalid = summary['invalid_time_rows']
        if daily_count != total or (len(equipment) <= 10000 and equipment_count != total):
            message, state, level = '焊接作业汇总、按日和设备作业数不一致', 'count_mismatch', logging.ERROR
        elif invalid:
            message, state = '源端作业存在无效结束时间，无法计入报表', 'invalid_source_time'
            level = logging.WARNING if total else logging.ERROR
        elif len(equipment) > 10000:
            message, state, level = '汇总与按日作业数一致，机器人工位分组超出展示上限', 'verified', logging.INFO
        else:
            message, state, level = '同口径焊接作业数已核对一致', 'verified', logging.INFO
        data_quality(logger, 'REPORT_AGGREGATE_DATA_QUALITY', message,
                     scope=query.model_dump(mode='json', exclude={'page', 'page_size', 'sort_by', 'descending'}),
                     level=level, state=state,
                     line_id=self.settings.device_id, source_id=self.source_identity(), stage='welding_statistics',
                     period_start=query.start.isoformat(), period_end=query.end.isoformat(),
                     summary_count=int(total), daily_count=int(daily_count), grouped_count=int(equipment_count), missing_count=int(invalid))
        result = summary_values(summary), [summary_values(row) for row in daily], [summary_values(row) for row in equipment], devices, association
        logger.info('welding common statistics line=%s start=%s end=%s elapsed_ms=%d',
                    self.settings.device_id, query.start, query.end, round((monotonic() - started) * 1000))
        return result, groups

    def _report_statistics(self, session: MySqlSession, kind: str, query: WeldingQuery) -> tuple[list[dict], list[dict], dict]:
        repo = self.repository
        projects = []
        if kind == 'parts':
            projects, totals = repo.part_statistics(session, query)
            return projects, [], totals
        speeds = repo.speed_distribution(session, query) if kind == 'jobs' else []
        return projects, speeds, {}

    def _monthly_statistics(self, session: MySqlSession, query: WeldingQuery, summary: dict, *,
                            rows: list[dict] | None = None) -> list[dict]:
        if summary['source_rows'] and not summary['job_count']:
            return []
        first = query.start.replace(day=1)
        month_start = query.end.replace(day=1)
        if first == month_start:
            totals_by_month = {first.isoformat()[:7]: {key: summary[key] for key in MONTHLY_JOB_METRICS}}
        elif summary['job_count']:
            if rows is None:
                rows = self.repository.monthly(session, query)
            totals_by_month = {row['production_month']: row for row in rows}
        else:
            totals_by_month = {}
        return self._monthly_rows(query, totals_by_month)

    @staticmethod
    def _monthly_rows(query: WeldingQuery, totals_by_month: dict[str, dict]) -> list[dict]:
        first = query.start.replace(day=1)
        month_start = query.end.replace(day=1)
        zero_totals = dict.fromkeys(MONTHLY_JOB_METRICS, 0)
        result = []
        while True:
            month = month_start.isoformat()[:7]
            month_end = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])
            totals = totals_by_month.get(month, zero_totals)
            result.append({**totals, 'production_month': month,
                           'period_start': max(query.start, month_start), 'period_end': min(query.end, month_end),
                           'welding_time': totals['working_hours'], 'waiting_time': None})
            if month_start == first:
                break
            month_start = (month_start - timedelta(days=1)).replace(day=1)
        return result

    @staticmethod
    def version(payload: dict) -> str:
        """Business/AI version shared by page and live export, not the snapshot checksum."""
        # Table pagination and generation time must not change the analysis source version.
        relevant = {key: payload[key] for key in ('summary', 'daily', 'equipment')}
        relevant['quality'] = payload['meta']['quality']
        relevant['source_updates'] = payload['meta']['data_updated_at']
        relevant['association'] = {key: payload['meta'].get(key) for key in ('unlinked_part_count', 'ambiguous_part_count', 'pending_metrics')}
        relevant['filters'] = {key: value for key, value in payload['query'].items()
                               if key not in ('page', 'page_size', 'sort_by', 'descending') and (key != 'group_by_project' or value)}
        return hashlib.sha256(json.dumps(relevant, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def dashboard(self, query: WeldingQuery, *, force: bool = False) -> dict:
        query = query.model_copy(update={'page': 1, 'page_size': 10, 'sort_by': 'time', 'descending': True})
        if self.snapshot_service is None:
            return self.report('jobs', query, dashboard=True, force=force)
        return self.page('dashboard', query, force=force)

    def page(self, kind: str, query: WeldingQuery, *, force: bool = False) -> dict:
        if kind != 'dashboard' and not is_report_type(kind):
            raise ValueError('焊接报表类型不支持')
        if kind == 'parts':
            query = query.model_copy(update={'part_state': query.part_state if query.part_state is not None else query.state, 'state': None})
        if self.snapshot_service is None:
            return self.dashboard(query, force=force) if kind == 'dashboard' else self.report(kind, query, force=force, include_monthly=kind == 'jobs')
        data = self.fetch_summary('dashboard' if kind == 'dashboard' else f'page:{kind}', query, force=force)
        payload = data.payload
        payload['meta']['analysis_enabled'] = self.settings.llm_enabled
        payload['meta']['report_data'] = {**data.meta, 'data_version': payload['data_version'], 'details_source': data.meta['source']}
        return payload

    def monthly_query(self, query: WeldingQuery) -> WeldingQuery:
        today = datetime.now(ZoneInfo(self.settings.weld_db_timezone)).date()
        start = recent_twelve_month_start(today)
        return self._aggregate_query(query.model_copy(update={'start': start, 'end': today, 'group_by_project': False}))

    def workpieces_page(self, query: WeldingQuery, *, force: bool = False) -> dict:
        if self.snapshot_service is None:
            return self.report('jobs', query, force=force, include_monthly=True, workpiece_page=True)
        data = self.fetch_summary('page:workpieces', query, force=force)
        payload = data.payload
        payload['workpiece_snapshot_version'] = data.meta['data_version']
        payload['meta']['analysis_enabled'] = self.settings.llm_enabled
        payload['meta']['report_data'] = {**data.meta, 'data_version': payload['data_version'], 'details_source': data.meta['source']}
        return payload

    def _load_workpiece_jobs(self, session: MySqlSession, query: WeldingQuery,
                             counts: dict[str, int]) -> dict[str, list[dict]]:
        selected: dict[str, int] = {}
        remaining = WORKPIECE_PAGE_JOB_BUDGET
        # Keep complete details for as many workpieces as the page budget permits.
        for serial in sorted(counts, key=counts.__getitem__):
            count = counts[serial]
            if count > remaining:
                break
            selected[serial] = count
            remaining -= count
        if not selected:
            return {}
        total = sum(selected.values())
        groups: dict[str, list[dict]] = {serial: [] for serial in selected}
        jobs, _ = self.repository.jobs(session, query, total=total, limit=total + 1,
                                       workpiece_only=True, workpiece_serials=tuple(selected))
        for job in jobs:
            serial = job.pop('workpiece_serial')
            groups[serial].append(mapped_row(job, 'jobs'))
        if any(len(groups[serial]) != count for serial, count in selected.items()):
            raise MySqlUnavailable('工件汇总与作业明细数量不一致，请重试刷新报表')
        return groups

    def workpiece_jobs_from_snapshot(self, query: WeldingQuery, serial: str, version: str,
                                     page: int, page_size: int) -> dict:
        if self.snapshot_service is None:
            raise WorkpieceSnapshotChanged('工件报表快照不可用，请刷新报表后重新打开')
        key = self._snapshot_key(query, 'page:workpieces')

        def project(payload: dict) -> dict:
            rows = payload['workpiece_jobs'].get(serial)
            if rows is None:
                if payload['workpiece_jobs_limited'] and any(row['serial_number'] == serial for row in payload['items']):
                    raise ValueError('当前工件的焊接作业未纳入明细快照，请缩小日期或筛选范围后查看')
                raise WorkpieceSnapshotChanged('当前工件不在这版报表中，请刷新报表后重新打开')
            offset = (page - 1) * page_size
            return {'items': rows[offset:offset + page_size], 'total': len(rows)}

        data = self.snapshot_service.read_version(key, version, project)
        if data is None:
            raise WorkpieceSnapshotChanged('工件报表已更新或快照已过期，请刷新报表后重新打开')
        return {**data.payload, 'report_data': data.meta}

    def workpiece_jobs(self, query: WeldingQuery) -> dict:
        if not query.serial_number.strip():
            raise ValueError('请选择工件流水号')
        with self.repository.client.snapshot() as session:
            rows, total = self.repository.jobs(session, query, workpiece_only=True)
        return {'items': [mapped_row(row, 'jobs') for row in rows], 'total': total}

    def _load_monthly_page(self, query: WeldingQuery) -> dict:
        with self.repository.client.snapshot() as session:
            totals = {row['production_month']: row for row in self.repository.monthly(session, query)}
        return {'rows': to_primitive(self._monthly_rows(query, totals))}

    def monthly_page(self, query: WeldingQuery, *, force: bool = False) -> dict:
        query = self.monthly_query(query)
        if self.snapshot_service is None:
            page = self._load_monthly_page(query)
        else:
            data = self.fetch_summary('page:monthly', query, force=force)
            page = {**data.payload, 'meta': {'report_data': data.meta}}
        # Parts are distinct within each month, then counted once per participating month.
        page['totals'] = {key: sum(row[key] for row in page['rows']) for key in MONTHLY_JOB_METRICS}
        return page

    def part(self, part_id: int, page: int = 1, page_size: int = 20) -> dict | None:
        repo = self.repository
        with repo.client.snapshot() as session:
            part = repo.part(session, part_id)
            if part is None:
                return None
            rows, total, ambiguous = repo.seams(session, part, page, page_size)
        return {'part': mapped_row(part, 'parts'), 'items': [mapped_row(row, 'seams') for row in rows],
                'total': total, 'association_status': 'pending_verification' if ambiguous else 'exact_serial_match',
                'notice': '工件流水号无效或存在多条归属，暂不展示焊缝关联' if ambiguous else '按完整流水号精确关联；机器人跨表映射待确认'}

    def health(self) -> dict:
        with self.repository.client.snapshot() as session:
            info = self.repository.source_info(session)
        return to_primitive({'connected': True, **info})
