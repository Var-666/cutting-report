from __future__ import annotations

import hashlib
import logging
import threading
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
from functools import wraps
from time import monotonic, time
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from collections import Counter

from app.config import Settings
from app.modules.reports.analysis.prompts import PROMPT_VERSION
from app.modules.reports.repository import MetadataRepository
from app.models.domain import (
    AnalysisResult,
    EquipmentRecord,
    LeadershipReportResult,
    WorkshopRecord,
    ReportFilter,
    to_primitive,
)
from app.modules.reports.analysis.llm import (
    AnalysisCapacityError, AnalysisInputTooLarge, AnalysisOutputValidationError,
    LlmRequestTimeout, LlmService, analysis_error_message, generation_priority, is_background_llm_work,
)
from app.modules.reports.analysis.execution import (
    AnalysisDataVersionMismatch, AnalysisUnavailableError, analysis_observation, analysis_operation, analysis_prepared, analysis_queue_remaining, analysis_stage,
    current_analysis_id, observe_analysis_quality,
)
from app.core.report_deadline import ReportOperationTimeout, ensure_time_remaining, remaining_seconds
from app.core.request_cancellation import SqlRequestCancelled, current_request_id, sql_request_cancellations

from app.modules.reports.analysis.common import (
    _fact, _plain_language, _table, generate_data_version, normalize_analysis_context,
)
from app.modules.reports.analysis.leadership import build_context as build_leadership_context
from app.modules.reports.analysis.workshop import build_context as build_workshop_context
from app.modules.reports.analysis.equipment import build_context as build_equipment_context
from app.modules.reports.analysis.brief import period_scope
from app.modules.cutting.service import QueryService
from app.modules.reports.closing_comparison import Window


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.report_analysis_service')


def _present_analysis(result: AnalysisResult) -> AnalysisResult:
    """Translate display copy without changing source statistics."""
    for field in ("overview", "features", "alerts", "suggestions"):
        setattr(result, field, _plain_language(getattr(result, field)))
    result.facts = [
        {
            key: _plain_language(value) if key in {"label", "value", "source"} and isinstance(value, str) else value
            for key, value in fact.items()
        }
        for fact in result.facts
    ]
    return result


def analysis_period_label(start: date, end: date) -> str:
    return start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"


def leadership_analysis_source_version(report: LeadershipReportResult | dict) -> str:
    data = to_primitive(report)
    relevant = {
        key: data.get(key)
        for key in (
            "report_month",
            "period_start",
            "period_end",
            "daily_records",
            "monthly_records",
            "current_month_total",
            "comparison_total",
            "comparison_start",
            "comparison_end",
            "year_ago_total",
            "project_distribution",
        )
    }
    return generate_data_version(relevant)


def workshop_analysis_source_version(report_date: str, records: list) -> str:
    def task_id(row) -> str:
        if isinstance(row, dict):
            return str(row.get("task_id") or "")
        return str(getattr(row, "task_id", ""))

    ordered = sorted(records, key=task_id)
    return generate_data_version(
        {"report_date": report_date, "records": to_primitive(ordered)}
    )


def equipment_analysis_source_version(task_report: dict) -> str:
    relevant = {
        key: task_report.get(key)
        for key in (
            "report_date",
            "period_start",
            "period_end",
            "records",
            "summary",
            "units",
            "equipment_scope",
            "energy_notice",
        )
    }
    relevant["records"] = sorted(
        task_report.get("records") or [],
        key=lambda row: str(row.get("task_id") or ""),
    )
    relevant["equipment_scope"] = sorted(task_report.get("equipment_scope") or [])
    return generate_data_version(relevant)


def analysis_table_source_version(rows: list) -> str:
    """Return a stable version for one complete analysis table."""
    return generate_data_version({"rows": to_primitive(rows)})


def combined_analysis_source_version(primary: str, secondary: str | None = None) -> str:
    """Join both visible report-table versions into one analysis version."""
    return f"{primary}.{secondary or primary}"


def _require_current_data_version(expected: str | None, actual: str) -> None:
    if expected and expected != actual:
        raise AnalysisDataVersionMismatch(
            "报表数据已更新，请刷新当前报表后重新生成智能分析。"
        )


def _report_analysis_operation(report_type: str):
    def decorate(method):
        @wraps(method)
        def wrapped(self, *args, **kwargs):
            value = args[0] if args else kwargs.get("report", kwargs.get("report_date", ""))
            report_date = str(value.report_month) if report_type == "leadership" else str(value)
            reuse_key, _ = self._reuse_identity(report_type, value, kwargs)
            kwargs['_reuse_key'] = reuse_key
            try:
                with analysis_operation(self.settings, report_type, report_date,
                                        background=is_background_llm_work()):
                    return method(self, *args, **kwargs)
            except (AnalysisUnavailableError, ReportOperationTimeout):
                cached = self.cached_analysis(report_type, value, **kwargs)
                if cached:
                    analysis_observation(cache='historical')
                    logger.info('analysis reused after refresh failure: device=%s report_type=%s report_date=%s',
                                self.settings.device_id, report_type, report_date)
                    return cached
                raise
        return wrapped
    return decorate


class ReportAnalysisService:
    def __init__(self, settings: Settings, metadata: MetadataRepository, *, query_service: QueryService | None = None) -> None:
        self.settings = settings
        self.metadata = metadata
        self.query_service = query_service
        self.llm = LlmService(settings, metadata.database)
        self.timezone = ZoneInfo(settings.timezone)
        self._generation_guard = threading.Lock()
        self._generation_locks: dict[str, dict] = {}

    def _reuse_identity(self, report_type: str, value, options: dict) -> tuple[str, str | None]:
        label = str(value)
        if report_type == 'leadership':
            label = (analysis_period_label(value.period_start, value.period_end)
                     if value.period_start and value.period_end else value.report_month.strftime('%Y-%m'))
        scope = period_scope(report_type, label)
        filters = {key: item for key, item in (options.get('cache_filters') or {}).items() if item is not None and item != ''}
        end = date.fromisoformat(scope['period_end'])
        end_month = end.year * 12 + end.month - 1
        default_months = [f'{month // 12:04d}-{month % 12 + 1:02d}' for month in range(end_month - 11, end_month + 1)]
        months = []
        if report_type != 'workshop':
            first, last = filters.pop('summary_period_start', None), filters.pop('summary_period_end', None)
            if first and last:
                start_month = int(str(first)[:4]) * 12 + int(str(first)[5:7]) - 1
                last_month = int(str(last)[:4]) * 12 + int(str(last)[5:7]) - 1
                months = [f'{month // 12:04d}-{month % 12 + 1:02d}' for month in range(start_month, last_month + 1)]
            else:
                rows = options.get('monthly_records') if report_type == 'leadership' else options.get('energy_summary_rows')
                if rows is not None:
                    months = sorted({str(row.get('period_start') or row.get('month') or row.get('report_date'))[:7]
                                     for row in to_primitive(rows) if row.get('period_start') or row.get('month') or row.get('report_date')})
                else:
                    months = default_months
        units = (options.get('energy_units') or {}) if report_type == 'equipment' else {}
        summary_rows = options.get('energy_summary_rows') or []
        if report_type == 'leadership':
            summary_rows = options.get('monthly_records')
            if summary_rows is None:
                summary_rows = value.monthly_records
        row_months = sorted({str(row.get('period_start') or row.get('month') or row.get('report_date'))[:7]
                             for row in to_primitive(summary_rows)
                             if row.get('period_start') or row.get('month') or row.get('report_date')})
        identity = dict(scope=scope, filters=filters, summary_months=months, units=units, date_basis='end_time',
                        machine_no=self.settings.report_machine_no, summary_row_months=row_months)
        business_window = options.get('business_window')
        if business_window is not None:
            identity['business_window'] = tuple(stamp.isoformat() for stamp in business_window)
        key = generate_data_version(identity)
        default = (business_window is None and scope['period_mode'] in {'month', 'day'} and not filters
                   and (report_type == 'workshop' or months == default_months))
        lookup = scope['period_start'][:7] if report_type == 'leadership' else scope['period_start']
        return key, lookup if default else None

    def cached_analysis(self, report_type: str, value, **options) -> AnalysisResult | None:
        reuse_key, default_date = self._reuse_identity(report_type, value, options)
        cached = self.metadata.get_reusable_analysis(reuse_key)
        if cached is None and default_date is not None:
            cached = self.metadata.get_latest_analysis(report_type=report_type, report_date=default_date,
                model_name=self.settings.llm_model, prompt_version=PROMPT_VERSION, historical=True, legacy_only=True)
        if cached is None:
            return None
        cached['cache_note'] = '沿用同一报表范围的历史成功分析；分析依据为原生成时的数据，请结合本次报表核对。'
        return self._cached_result(cached)

    @contextmanager
    def _process_generation(self, cache_key: str, priority):
        from app.core.process_lock import FileLock
        lock = FileLock(self.settings.data_dir / ".coordination" / f"analysis-{cache_key}.lock")
        priority_path = lock.path.with_suffix(".foreground.lock")
        foreground_lock = FileLock(priority_path) if not is_background_llm_work() else None

        class SharedPriority:
            def is_set(self):
                if priority.is_set():
                    return True
                probe = FileLock(priority_path)
                if probe.acquire(blocking=False):
                    probe.release()
                    return False
                return True

        deadline = monotonic() + analysis_queue_remaining(self.settings)
        waited = False
        try:
            if foreground_lock:
                foreground_lock.acquire(blocking=False)
            with analysis_stage("same_version_wait"):
                while not lock.acquire(blocking=False):
                    waited = True
                    if foreground_lock and foreground_lock.handle is None:
                        foreground_lock.acquire(blocking=False)
                    ensure_time_remaining()
                    if sql_request_cancellations.is_cancelled(current_request_id.get()):
                        raise SqlRequestCancelled("智能分析请求已取消")
                    if monotonic() >= deadline:
                        raise AnalysisUnavailableError("智能分析排队超时，请稍后重试。")
                    threading.Event().wait(0.05)
            previous = self.metadata.generation(cache_key) if waited else None
            if previous and previous["status"] == "failed":
                error_type = {"AnalysisUnavailableError": AnalysisUnavailableError,
                              "ReportOperationTimeout": ReportOperationTimeout}[previous["error_type"]]
                raise error_type(previous["error_message"])
            shared = bool(previous and previous["status"] == "completed")
            attempt = uuid4().hex
            if not shared:
                self.metadata.start_generation(cache_key, attempt, time())
            status, error_type, message = "completed", None, None
            try:
                with generation_priority(SharedPriority()):
                    yield shared
            except (AnalysisUnavailableError, ReportOperationTimeout) as exc:
                status, error_type, message = "failed", type(exc).__name__, str(exc)
                raise
            except BaseException:
                status = "interrupted"
                raise
            finally:
                if not shared:
                    self.metadata.finish_generation(cache_key, attempt, status, time(), error_type, message)
        finally:
            lock.release()
            if foreground_lock:
                foreground_lock.release()

    @contextmanager
    def _single_generation(self, cache_key: str):
        """Coalesce concurrent generation for one version inside this process."""
        with self._generation_guard:
            state = self._generation_locks.get(cache_key)
            if state is None:
                state = {"lock": threading.Lock(), "users": 0, "foreground_users": 0,
                         "priority": threading.Event(), "error": None}
                self._generation_locks[cache_key] = state
            was_inflight = state["users"] > 0
            state["users"] += 1
            foreground = not is_background_llm_work()
            if foreground:
                state["foreground_users"] += 1
                state["priority"].set()
            # Reserve the first producer while registering it, so a later forced
            # caller cannot overtake it and cause two generations of one version.
            acquired = state["lock"].acquire(blocking=False)
        deadline = monotonic() + analysis_queue_remaining(self.settings)
        try:
            with analysis_stage("same_version_wait"):
                while not acquired:
                    ensure_time_remaining()
                    if sql_request_cancellations.is_cancelled(current_request_id.get()):
                        raise SqlRequestCancelled("智能分析请求已取消")
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise AnalysisUnavailableError("智能分析排队超时，请稍后重试。")
                    report_remaining = remaining_seconds()
                    if report_remaining is not None:
                        remaining = min(remaining, max(0.001, report_remaining))
                    acquired = state["lock"].acquire(timeout=min(0.1, remaining))
            ensure_time_remaining()
            if sql_request_cancellations.is_cancelled(current_request_id.get()):
                raise SqlRequestCancelled("智能分析请求已取消")
            if was_inflight and state["error"] is not None:
                # Share this attempt's failure only with its current waiters.
                # Once they leave, a later explicit retry creates a fresh state.
                error_type, message = state["error"]
                raise error_type(message)
            with self._process_generation(cache_key, state["priority"]) as cross_process_wait:
                try:
                    yield was_inflight or cross_process_wait
                except (AnalysisUnavailableError, ReportOperationTimeout) as exc:
                    state["error"] = (type(exc), str(exc))
                    raise
        finally:
            if acquired:
                state["lock"].release()
            with self._generation_guard:
                if foreground:
                    state["foreground_users"] -= 1
                    if state["foreground_users"] == 0:
                        state["priority"].clear()
                state["users"] -= 1
                if state["users"] == 0:
                    self._generation_locks.pop(cache_key, None)

    def latest_default_analysis(self, report_type: str, report_date: date) -> AnalysisResult | None:
        lookup_date = report_date.strftime("%Y-%m") if report_type == "leadership" else report_date.isoformat()
        cached = self.metadata.get_latest_analysis(
            report_type=report_type, report_date=lookup_date,
            model_name=self.settings.llm_model, prompt_version=PROMPT_VERSION,
        )
        if cached is None:
            cached = self.metadata.get_latest_analysis(report_type=report_type, report_date=lookup_date,
                model_name=self.settings.llm_model, prompt_version=PROMPT_VERSION, historical=True)
            if cached:
                cached['cache_note'] = '正在更新分析，继续展示同一报表范围的历史成功结果。'
        elif cached.get('data_version'):
            current = self.metadata.get_analysis_source_version(report_type=report_type, report_date=lookup_date)
            if current and current['data_version'] != cached['data_version']:
                cached['cache_note'] = '数据已更新，当前沿用历史成功分析；原生成时间和分析依据保持不变。'
        return self._cached_result(cached) if cached else None

    @staticmethod
    def _cached_result(cached: dict) -> AnalysisResult:
        allowed = {key: value for key, value in cached.items() if key in AnalysisResult.__dataclass_fields__}
        allowed["cached"] = True
        return _present_analysis(AnalysisResult(**allowed))

    def _get_cached_analysis(
        self,
        *,
        cache_key: str,
        report_type: str,
        report_date: str,
        data_version: str,
    ) -> AnalysisResult | None:
        with analysis_stage("cache"):
            cached = self.metadata.get_analysis(
                cache_key,
                report_type=report_type,
                report_date=report_date,
                data_version=data_version,
            )
        if not cached or cached.get("data_version") not in (None, data_version):
            return None
        cached["data_version"] = data_version
        analysis_observation(cache="hit")
        return self._cached_result(cached)

    def _analyze(
        self,
        *,
        report_type: str,
        report_date: str,
        context: dict,
        force: bool,
        source_data_version: str | None = None,
        publish_latest: bool = False,
        reuse_key: str | None = None,
        record_source_version: bool = True,
        ongoing_until: datetime | None = None,
    ) -> AnalysisResult:
        if not self.settings.llm_enabled:
            raise AnalysisUnavailableError(
                "大模型智能分析未启用，请先完成配置。"
            )
        context['scope'].update(device_id=self.settings.device_id, line_name=self.settings.device_name)
        ongoing_notice = '当前统计周期尚未结束（包含今日实时数据），与上一完整周期的任务量对比仅作进度参考，不代表全天最终产出下降。'
        quality = [item for item in context['data_quality'] if item != ongoing_notice]
        now = datetime.now(self.timezone)
        today = now.date().isoformat()
        if (now < ongoing_until if ongoing_until is not None
                else context['scope']['period_start'] <= today <= context['scope']['period_end']):
            quality.append(ongoing_notice)
        context['data_quality'] = quality
        for references in context['_references'].values():
            for reference in references:
                reference.setdefault("device_id", self.settings.device_id)
                reference.update(period_start=context['scope']['period_start'],
                                 period_end=context['scope']['period_end'])
        primitive_context, canonical = normalize_analysis_context(context)
        input_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        data_version = source_data_version or input_hash
        engine = f"model:{self.settings.llm_model}"
        cache_key = hashlib.sha256(
            f"{self.settings.device_id}|{self.settings.source_fingerprint}|{PROMPT_VERSION}|{report_type}|{report_date}|{engine}|{data_version}|{input_hash}|{reuse_key or ''}".encode(
                "utf-8"
            )
        ).hexdigest()
        scope = context['scope']

        def observe_quality(*, verified):
            observe_analysis_quality(self.settings, report_type, scope['period_start'], scope['period_end'],
                                     reuse_key or report_type, data_version, verified=verified)

        analysis_prepared()
        if record_source_version:
            self.metadata.save_analysis_source_version(
                report_type=report_type,
                report_date=report_date,
                data_version=data_version,
                updated_at=datetime.now(self.timezone).isoformat(timespec="seconds"),
            )
        if not force:
            cached = self._get_cached_analysis(
                cache_key=cache_key,
                report_type=report_type,
                report_date=report_date,
                data_version=data_version,
            )
            if cached:
                return cached

        # Periodic rounds must each call the model even if an older round for
        # this exact input is still running. Page/manual callers keep single-flight.
        generation = (nullcontext(False) if force and is_background_llm_work()
                      else self._single_generation(cache_key))
        with generation as waited_for_same_version:
            # Always recheck after acquiring the key lock. Normal requests share the
            # cache; simultaneous forced requests share the result generated by the
            # first waiter, while a later manual refresh still generates a new result.
            if not force or waited_for_same_version:
                cached = self._get_cached_analysis(
                    cache_key=cache_key,
                    report_type=report_type,
                    report_date=report_date,
                    data_version=data_version,
                )
                if cached:
                    if waited_for_same_version:
                        analysis_observation(cache="shared")
                    return cached

            try:
                result = self.llm.analyze_context(report_type, primitive_context)
                ensure_time_remaining()
                if result.mode != "model":
                    raise AnalysisOutputValidationError(
                        "LLM 分析结果未标记为模型输出"
                    )
            except (SqlRequestCancelled, ReportOperationTimeout):
                raise
            except AnalysisInputTooLarge as exc:
                raise AnalysisUnavailableError(str(exc)) from exc
            except (AnalysisCapacityError, LlmRequestTimeout, httpx.HTTPError) as exc:
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                logger.warning(
                    "report model request failed: device=%s report_type=%s report_date=%s error_type=%s upstream_status=%s",
                    self.settings.device_id, report_type, report_date, type(exc).__name__, status,
                )
                raise AnalysisUnavailableError(analysis_error_message(exc)) from exc
            except AnalysisOutputValidationError as exc:
                observe_quality(verified=False)
                logger.warning("LLM analysis response cannot be displayed: device=%s report_type=%s report_date=%s analysis_id=%s reason=%s",
                               self.settings.device_id, report_type, report_date, current_analysis_id(), exc)
                raise AnalysisUnavailableError(analysis_error_message(exc)) from exc
            except Exception as exc:
                logger.exception("LLM analysis failed")
                raise AnalysisUnavailableError(
                    "大模型智能分析暂不可用，请稍后重试。"
                ) from exc

            result.facts = primitive_context.get("facts", [])
            _present_analysis(result)
            result.data_version = data_version
            result.generated_at = datetime.now(self.timezone).isoformat(timespec="seconds")
            result.cached = False
            analysis_observation(cache="generated")
            payload = to_primitive(result)
            self.metadata.save_analysis(
                cache_key=cache_key,
                report_type=report_type,
                report_date=report_date,
                input_hash=input_hash,
                data_version=data_version,
                status=result.status,
                mode="model",
                model_name=self.settings.llm_model,
                prompt_version=PROMPT_VERSION,
                result=payload,
                generated_at=result.generated_at,
                publish_latest=publish_latest,
                reuse_key=reuse_key,
            )
            observe_quality(verified=True)
            return result

    @_report_analysis_operation("leadership")
    def analyze_leadership(
        self,
        report: LeadershipReportResult,
        *,
        monthly_records: list | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        summary_rows = report.monthly_records if monthly_records is None else monthly_records
        source_data_version = combined_analysis_source_version(
            leadership_analysis_source_version(report),
            analysis_table_source_version(summary_rows),
        )
        _require_current_data_version(expected_data_version, source_data_version)
        records = None
        if self.query_service is not None:
            scope = period_scope('leadership', analysis_period_label(report.period_start, report.period_end)
                                 if report.period_start and report.period_end else report.report_month.strftime('%Y-%m'))
            records = self.query_service.fetch_summary_data(ReportFilter(report_date=date.fromisoformat(scope['period_start']),
                period_start=date.fromisoformat(scope['period_start']), period_end=date.fromisoformat(scope['period_end'])), force=force).summary_records
        context = build_leadership_context(report, summary_rows, records)
        return self._analyze(
            report_type="leadership",
            report_date=context["report_month"],
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            reuse_key=_reuse_key,
        )

    @_report_analysis_operation("workshop")
    def analyze_workshop(
        self,
        report_date: str,
        records: list[WorkshopRecord],
        *,
        comparison_records: list[WorkshopRecord] | None = None,
        comparison_date: str | None = None,
        year_ago_records: list[WorkshopRecord] | None = None,
        year_ago_date: str | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        business_window: Window | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        source_data_version = combined_analysis_source_version(
            workshop_analysis_source_version(report_date, records)
        )
        _require_current_data_version(expected_data_version, source_data_version)
        context = build_workshop_context(
            report_date, records,
            comparison_records=comparison_records,
            comparison_date=comparison_date,
            year_ago_records=year_ago_records,
            year_ago_date=year_ago_date,
        )
        if business_window is not None:
            start, end = business_window
            context['scope'].update(window_start=start.isoformat(), window_end=end.isoformat())
        return self._analyze(
            report_type="workshop",
            report_date=report_date,
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            reuse_key=_reuse_key,
            record_source_version=business_window is None and not any(
                value and (key != 'confirmation_status' or value != 'all')
                for key, value in (cache_filters or {}).items()
            ),
            ongoing_until=business_window[1] if business_window is not None else None,
        )

    @_report_analysis_operation("workshop")
    def analyze_comprehensive(
        self, report_date: str, issues: list[dict], *, business_window: Window,
        cache_filters: dict, _reuse_key: str | None = None,
    ) -> AnalysisResult:
        scope = period_scope("workshop", report_date)
        scope.update(analysis_focus="task_anomalies", brief_style="diagnostic",
                     window_start=business_window[0].isoformat(), window_end=business_window[1].isoformat(),
                     comprehensive_device_ids=[row["id"] for row in cache_filters["comprehensive"]])
        counts = Counter(reason for issue in issues for reason in issue["reasons"])
        devices = Counter(issue["device"] for issue in issues)
        breakdown = "，".join(f"{reason} {count} 项" for reason, count in counts.items())
        facts = [_fact("F020", "待核查任务", f"共 {len(issues)} 项" + (f"，{breakdown}" if breakdown else ""),
                       "仅统计本次查询区间；同一任务可以命中多项规则。")]
        if devices:
            facts.append(_fact("F021", "涉及设备", "，".join(f"{name} {count} 项" for name, count in devices.items()),
                               "按设备统计待核查任务。"))
            patterns = Counter((issue["device"], tuple(issue["reasons"])) for issue in issues)
            facts.append(_fact("F022", "各设备异常组合", "。".join(
                f"{name} {count} 项：{'、'.join(reasons)}" for (name, reasons), count in patterns.items()),
                "每项为一条任务，同组规则在同一任务上出现。"))
        references = [
            {"kind": "task", "id": f"{row['device_id']}:{row['task_id']}", "device_id": row["device_id"],
             "task_id": row["task_id"], "label": row["device"],
             "production_date": row["time"].date().isoformat() if row["time"] else None}
            for row in issues
        ]
        candidate_id = "C_task_quality"
        context = {
            "scope": scope, "facts": facts,
            "candidates": [{
                "id": candidate_id, "category": "data_quality", "title": "本期异常任务",
                "required": True, "priority": 4, "evidence_ids": [fact["id"] for fact in facts],
                "reference_count": len(references),
                "boundary": "只解释已命中的异常规则及可核查影响。不要估计停机、延误或故障原因。",
            }] if issues else [],
            "tables": [_table("异常任务样本", [
                {"task_id": ref["id"], "device": row["device"], "time": row["time"],
                 "reasons": row["reasons"], "cut_length": row["cut_length"],
                 "groove_length": row["groove_length"], "work_time": row["work_time"]}
                for row, ref in zip(issues, references, strict=True)
            ])],
            "_references": {candidate_id: references} if issues else {},
            "data_quality": ["这些是待核查的任务记录，缺少停机、延误时长和现场故障原因的数据。"],
        }
        return self._analyze(report_type="workshop", report_date=report_date, context=context, force=False,
                             reuse_key=_reuse_key, record_source_version=False, ongoing_until=business_window[1])

    @_report_analysis_operation("equipment")
    def analyze_equipment(
        self,
        report_date: str,
        records: list[EquipmentRecord],
        *,
        energy_data_mode: str = "unavailable",
        energy_units: dict[str, str] | None = None,
        energy_notice: str = "",
        energy_summary_rows: list[dict] | None = None,
        comparison_records: list[EquipmentRecord] | None = None,
        comparison_date: str | None = None,
        year_ago_records: list[EquipmentRecord] | None = None,
        year_ago_date: str | None = None,
        source_data_version: str | None = None,
        expected_data_version: str | None = None,
        force: bool = False,
        publish_latest: bool = False,
        cache_filters: dict | None = None,
        _reuse_key: str | None = None,
    ) -> AnalysisResult:
        if source_data_version is not None:
            source_data_version = combined_analysis_source_version(
                source_data_version,
                analysis_table_source_version(energy_summary_rows or []),
            )
            _require_current_data_version(expected_data_version, source_data_version)
        context = build_equipment_context(
            report_date, records,
            energy_data_mode=energy_data_mode,
            energy_units=energy_units,
            energy_notice=energy_notice,
            energy_summary_rows=energy_summary_rows,
            comparison_records=comparison_records,
            comparison_date=comparison_date,
            year_ago_records=year_ago_records,
            year_ago_date=year_ago_date,
        )
        return self._analyze(
            report_type="equipment",
            report_date=report_date,
            context=context,
            force=force,
            source_data_version=source_data_version,
            publish_latest=publish_latest,
            reuse_key=_reuse_key,
        )
