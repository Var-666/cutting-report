from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from psycopg import Error as PostgresError

from app.config import Settings
from app.core.report_deadline import ReportOperationTimeout
from app.models.domain import to_primitive
from app.models.report_contracts import ReportAnalysis
from app.modules.profile_cutting.contracts import ProfileCuttingReport
from app.modules.reports.analysis.execution import (
    AnalysisDataVersionMismatch, AnalysisUnavailableError, analysis_operation, analysis_prepared,
)
from app.modules.reports.analysis.generation import AnalysisGeneration
from app.modules.reports.analysis.profiles import prepare_profile
from app.modules.reports.analysis.display_contract import build_analysis_display
from app.modules.reports.analysis.llm import (
    AnalysisCapacityError, AnalysisInputTooLarge, AnalysisOutputValidationError, LlmService, analysis_error_message,
)
from app.modules.reports.analysis.prompts import PROMPT_VERSION
from app.modules.reports.analysis.insights import add_insight
from app.modules.reports.analysis.common import format_duration
from app.modules.reports.repository import MetadataRepository, AnalysisIdentity
from app.modules.reports.snapshot_repository import fingerprint


SCENE = 'profile_cutting'
PROFILE_PROMPT_VERSION = f'{PROMPT_VERSION}:profile-cutting-v7'


def analysis_context(report: ProfileCuttingReport, settings: Settings) -> dict:
    start, end = report.start.isoformat(), report.end.isoformat()
    source = f'{settings.device_name} · {start} 至 {end}（北京时间）'
    summary = report.summary
    unit = '小时' if report.granularity == 'hour' else '生产日'
    period_format = '%H:%M' if report.granularity == 'hour' else '%Y-%m-%d'
    ranked = sorted((bucket for bucket in report.trend if bucket.lot_count), key=lambda row: -row.lot_count)
    facts = [
        dict(id=identifier, label=label, value=f'{value} {suffix}', source=source)
        for identifier, label, value, suffix in (
            ('F001', '完工原料份数', summary.lot_count, '份'),
            ('F002', '套料零件数', summary.part_count, '件'),
            ('F003', '完工套料切割长度', summary.cut_length_m, '米'),
            ('F004', '开孔数', summary.hole_count, '个'),
            ('F007', '正常完工零件', summary.activity.completed_parts, '件'),
            ('F008', '异常完成零件', summary.activity.abnormal_parts, '件'),
            ('F009', '异常未完成零件', summary.activity.unfinished_parts, '件'),
            ('F010', '正常完工零件切割长度', summary.activity.part_length_m, '米'),
            ('F011', '自动运行时长', summary.activity.running if summary.activity.utilization is not None else None, '秒'),
            ('F012', '采集时段稼动率', summary.activity.utilization, '%'),
            ('F013', '报警时长', summary.activity.alarm if summary.activity.alarm else None, '秒'),
            ('F014', '急停时长', summary.activity.stopped if summary.activity.stopped else None, '秒'),
            ('F015', '本期有记录且期末正常在制的套料', report.active_count, '份'),
            ('F016', '本期完工套料中的异常或待核对任务', report.exception_count, '份'),
            ('F017', '缺少套料号或零件号的状态记录（不计件）', summary.activity.unidentified_samples, '条'),
            ('F018', '正常完工中曾异常的零件', summary.activity.recovered_parts, '件'),
            ('F019', '有效采集时长', round(summary.activity.observed_seconds, 2), '秒'),
            ('F021', '日历采集覆盖率', summary.activity.coverage, '%'),
            ('F005', f'有完工记录的{unit}数', len(ranked), '个'),
        ) if value is not None
    ]
    if ranked:
        peak = ranked[0]
        period = peak.period.strftime(period_format)
        ties = sum(bucket.lot_count == peak.lot_count for bucket in ranked)
        value = (f'{period} 时段完工 {peak.lot_count} 份' if ties == 1
                 else f'{period} 等 {ties} 个时段并列，每个时段完工 {peak.lot_count} 份')
        facts.append(dict(id='F006', label='完工最多的时段', value=value, source=source))
    candidates = [dict(id='C_production', category='production', title='生产与设备运行',
                       evidence_ids=[fact['id'] for fact in facts], priority=1)]
    quality = []
    if summary.activity.coverage is None or summary.activity.observed_seconds < summary.activity.expected_seconds:
        quality.append('采集未覆盖整个已过日历区间，不可据此推断全天效率或停机原因。')
    if summary.activity.unidentified_samples:
        quality.append('缺少标识的状态记录未计入件数，不能将采样条数换算为产量。')
    if summary.review_count:
        note = f'{summary.review_count} 份套料存在缺失或冲突指标，对应数值暂缓计入零件数、切割长度或开孔数汇总'
        facts.append(dict(id='F020', label='待核对套料', value=note, source=source))
        quality.append(note)
        candidates.append(dict(id='C_quality', category='data_quality', title='套料指标待核对',
                               evidence_ids=['F020'], required=True, priority=2))
    context = {
        'metric_values': {'F001': summary.lot_count, 'F002': summary.part_count, 'F003': summary.cut_length_m,
                          'F007': summary.activity.completed_parts, 'F012': summary.activity.utilization,
                          'F016': report.exception_count},
        'scope': dict(device_id=settings.device_id, report_type=SCENE, period_start=start, period_end=end,
                      period_mode='day' if start == end else 'range', line_name=settings.device_name),
        'facts': facts,
        'candidates': candidates,
        '_references': {candidate['id']: [] for candidate in candidates},
        'data_quality': quality,
        'tables': [dict(name=f'完工套料最多的{unit}（最多 7 项）',
                        rows=[{**bucket.model_dump(exclude={'period'}), 'period': bucket.period.strftime(period_format)}
                              for bucket in ranked[:7]])],
    }

    activity = summary.activity
    if activity.completed_parts:
        add_insight(context, 'C_production', 'F051', '完工构成',
                    f'正常完工 {activity.completed_parts} 件，其中 {activity.recovered_parts} 件曾出现异常'
                    f'（{activity.recovered_parts / activity.completed_parts:.1%}）。')
    if activity.observed_seconds and activity.utilization is not None:
        states = [('待机', activity.idle), ('暂停', activity.paused), ('报警', activity.alarm),
                  ('急停', activity.stopped), ('上电', activity.powered)]
        label, seconds = max(states, key=lambda item: item[1])
        text = f'有效采集 {format_duration(activity.observed_seconds)}，自动运行占 {activity.utilization:.1f}%。'
        if seconds:
            text += f'非运行状态中{label}最长，共 {format_duration(seconds)}。'
        add_insight(context, 'C_running', 'F052', '采集时段运行构成', text)
    if report.active_count or report.exception_count or activity.unfinished_parts:
        add_insight(context, 'C_unfinished', 'F053', '期末任务',
                    f'本期记录异常未完成零件 {activity.unfinished_parts} 件。本期有记录的套料中，'
                    f'期末正常在制 {report.active_count} 份，已完工且异常或待核对 {report.exception_count} 份。')
    if ranked:
        candidates.append(dict(id='C_peak', category='distribution', title='完工分布',
                               evidence_ids=['F006'], priority=1, statement='F006'))
        context['_references']['C_peak'] = []
    return context


class ProfileCuttingAnalysis:
    def __init__(self, settings: Settings, metadata: MetadataRepository) -> None:
        self.settings = settings
        self.metadata = metadata
        self.generation = AnalysisGeneration(settings, metadata)

    @property
    def unavailable_reason(self) -> str | None:
        if not self.settings.llm_enabled:
            return '智能分析模型尚未启用'
        if not all((self.settings.llm_base_url.strip(), self.settings.llm_model.strip(), self.settings.llm_api_key.strip())):
            return '智能分析模型配置不完整，请核对接口地址、模型 ID 和密钥'
        return None

    def generate(self, report: ProfileCuttingReport, expected_version: str, force: bool) -> ReportAnalysis:
        if report.data_version != expected_version:
            raise AnalysisDataVersionMismatch('型材切割报表已更新，请刷新报表后重新生成分析')
        if reason := self.unavailable_reason:
            raise AnalysisUnavailableError(reason)
        report_date = f'{report.start} 至 {report.end}'
        ongoing = report.start <= datetime.now(ZoneInfo('Asia/Shanghai')).date() <= report.end
        key = fingerprint((self.metadata.analysis_scope, report_date, expected_version, ongoing,
                           self.settings.llm_model, PROFILE_PROMPT_VERSION))

        def cached_report() -> ReportAnalysis | None:
            cached = self.metadata.get_analysis(key, report_type=SCENE, report_date=report_date, data_version=expected_version)
            if cached and cached.get('status') == 'success' and cached.get('mode') == 'model':
                return ReportAnalysis.model_validate({**cached, 'cached': True})
            return None

        try:
            with analysis_operation(self.settings, SCENE, report_date):
                analysis_prepared()
                if not force and (cached := cached_report()) is not None:
                    return cached
                with self.generation.run(key) as shared:
                    if (not force or shared) and (cached := cached_report()) is not None:
                        return cached
                    context = analysis_context(report, self.settings)
                    context['scope']['ongoing'] = ongoing
                    prepare_profile(SCENE, context)
                    result = LlmService(self.settings, self.metadata.database).analyze_context(SCENE, context)
                    result.facts = context['facts']
                    result.display = build_analysis_display(result, report_type=SCENE, context=context)
                    result.data_version = expected_version
                    result.generated_at = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
                    self.metadata.save_analysis(
                        AnalysisIdentity(
                            cache_key=key,
                            report_type=SCENE,
                            report_date=report_date,
                            input_hash=fingerprint(context),
                            data_version=expected_version,
                            model_name=self.settings.llm_model,
                            prompt_version=PROFILE_PROMPT_VERSION,
                        ),
                        status='success',
                        mode='model',
                        result=to_primitive(result),
                        generated_at=result.generated_at,
                    )
                    return ReportAnalysis.model_validate(to_primitive(result))
        except (AnalysisOutputValidationError, AnalysisInputTooLarge, AnalysisCapacityError, ReportOperationTimeout,
                httpx.HTTPError, PostgresError, OSError) as exc:
            raise AnalysisUnavailableError(analysis_error_message(exc)) from None
