"""Workshop business workflows; HTTP and persistence are supplied by callers."""
from collections import defaultdict
from contextlib import suppress
from datetime import date, datetime
from time import time
from zoneinfo import ZoneInfo
from typing import Literal
from app.models.domain import WorkshopRecord, confirmation_rate, production_day, to_primitive
from app.models.workshop_requests import (
    ConfirmTaskRequest, ConfirmSnapshotTaskRequest, ConfirmTasksRequest,
    RevokeTaskRequest, CorrectTaskRequest,
)
from app.modules.cutting.statistics import build_top_cut_length_tasks, build_worker_work_summaries, build_workshop_task_distributions, task_period_totals
from app.modules.cutting.analysis.service import workshop_analysis_source_version
from app.modules.reports.periods import period_label, validate_report_range
from app.modules.reports.snapshots import SnapshotRefreshBusy
from app.modules.cutting.workshop_errors import DailyReportExistsError
from app.modules.cutting.workshop_sorting import sort_workshop_by_recency
from app.modules.cutting.range_reports import filter_workshop_records


class WorkshopTaskNotFoundError(ValueError):
    pass


def _workshop_trend(records: list[WorkshopRecord]) -> list[dict]:
    """Aggregate the filtered report rows into truthful daily KPI samples."""
    days: dict[str, list[WorkshopRecord]] = defaultdict(list)
    for row in records:
        stamp = production_day(row)
        if stamp is None:
            continue
        days[stamp.isoformat()].append(row)
    result = []
    for stamp, rows in sorted(days.items()):
        totals = task_period_totals(rows)
        task_count = len(rows)
        confirmed_count = sum(bool(row.confirmed_by) for row in rows)
        project_count = len({row.project_code for row in rows if row.project_code})
        result.append(
            {
                "report_date": stamp,
                "task_count": task_count,
                "cut_length_m": totals["cut_length_m"],
                "work_time_seconds": totals["work_time_seconds"],
                "pending_count": task_count - confirmed_count,
                "confirmed_count": confirmed_count,
                "project_count": project_count,
                "confirmation_rate": confirmation_rate(confirmed_count, task_count),
            }
        )
    return result


class WorkshopService:
    def __init__(self, reports, confirmations, settings, *, query_service=None, range_report_service=None, report_provider=None):
        self.reports = reports
        self.confirmations = confirmations
        self.settings = settings
        self.query_service = query_service
        self.range_report_service = range_report_service
        self.report_provider = report_provider

    def my_confirmed_tasks(self, start_date: date, end_date: date, page: int, page_size: int, user: dict):
        validate_report_range(start_date, end_date)
        items, total = self.confirmations.list_worker_tasks(worker_id=user['user_id'],
            start_date=start_date.isoformat(), end_date=end_date.isoformat(), page=page, page_size=page_size)
        return {'items': items, 'total': total, 'page': page, 'page_size': page_size,
                'start_date': start_date.isoformat(), 'end_date': end_date.isoformat()}

    def _records_for_date(self, report_date: date):
        report, records = self.reports.get_daily_report_records(report_date.isoformat())
        if report and report.get('scope_machine_no') != self.settings.report_machine_no:
            return None, []
        return report, records

    def latest_production_date(self, on_or_before: date, user: dict, *, refresh: bool = False) -> dict:
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            return self.report_provider.page('workshop:latest-date', {'report_date': on_or_before}, force=refresh)
        if self.query_service is None:
            raise RuntimeError('车间报表查询服务未配置')
        latest = self.query_service.latest_production_date(on_or_before)
        return {'report_date': latest.isoformat() if latest else None}

    def generate_daily_report(self, payload: ConfirmTaskRequest, user: dict):
        if self.query_service is None:
            raise RuntimeError('车间报表查询服务未配置')
        day = payload.report_date
        scope = {'report_date': day.isoformat(), 'source_mode': self.settings.effective_data_source_mode,
                 'scope_machine_no': self.settings.report_machine_no, 'user': user}
        ttl = min(60, self.settings.report_data_cache_seconds)
        if (ttl > 0 and self.report_provider is not None and self.report_provider.snapshot_service is not None
                and self.reports.get_daily_report(day.isoformat()) is None):
            cached = self.report_provider.cached_workshop(day, since=time() - ttl)
            if cached is not None and cached.workshop_records:
                # If another worker created the report meanwhile, fall through to the normal live sync.
                with suppress(DailyReportExistsError):
                    return self.reports.create_daily_report(**scope, records=cached.workshop_records,
                        now=datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds'))
        bundle = self.query_service.prepare_workshop_data(day)
        return self.reports.sync_daily_report(**scope, records=bundle.workshop_records,
            now=datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds'))

    def list_tasks(self, report_date: date, project_name: str | None, confirmation_status: Literal['all', 'confirmed', 'unconfirmed'], sort_mode: Literal['manager', 'worker'], page: int, page_size: int, warmup: bool, user: dict):
        report, records = self._records_for_date(report_date)
        provider = self.report_provider if self.report_provider is not None and self.report_provider.snapshot_service is not None else None
        if warmup and (report is None or not report['item_count']):
            if provider is not None:
                # Preload only. Return the saved state while the worker prepares the source.
                with suppress(SnapshotRefreshBusy):
                    provider.workshop_source(report_date, report_date)
            elif self.query_service is None:
                raise RuntimeError('车间报表查询服务未配置')
            else:
                self.query_service.prepare_workshop_data(report_date)
        if report is None:
            return {
                'report': None,
                'items': [],
                'page': 1,
                'page_size': page_size,
                'total': 0,
                'project_names': [],
                'confirmed_count': 0,
                'worker_summaries': [],
                'duration_distribution': [],
                'status_distribution': [],
                'top_cut_length_tasks': [],
                'analysis_source_version': workshop_analysis_source_version(report_date.isoformat(), []),
                'current_user': user,
            }
        if provider is not None:
            records = provider.saved_workshop_rows(report_date, records)
        elif self.query_service:
            records = self.query_service.enrich_ship_names(records)
        analysis_source_version = workshop_analysis_source_version(report_date.isoformat(), records)
        project_names = sorted({row.project_code for row in records if row.project_code})
        if project_name:
            records = [row for row in records if row.project_code == project_name]
        confirmed_count = sum((1 for row in records if row.confirmed_by))
        worker_summaries = build_worker_work_summaries(records) if user.get('role') in {'admin', 'member'} else []
        if confirmation_status == 'confirmed':
            records = [row for row in records if row.confirmed_by]
        elif confirmation_status == 'unconfirmed':
            records = [row for row in records if not row.confirmed_by]
        distributions = build_workshop_task_distributions(records)
        top_cut_length_tasks = build_top_cut_length_tasks(records)
        records = sort_workshop_by_recency(records, self.settings.timezone)
        total = len(records)
        start = (page - 1) * page_size
        items = to_primitive(records[start:start + page_size])
        return {
            'report': report,
            'items': items,
            'page': page,
            'page_size': page_size,
            'total': total,
            'project_names': project_names,
            'confirmed_count': confirmed_count,
            'worker_summaries': to_primitive(worker_summaries),
            **distributions,
            'top_cut_length_tasks': to_primitive(top_cut_length_tasks),
            'analysis_source_version': analysis_source_version,
            'current_user': user,
        }

    def list_range_tasks(self, start_date: date, end_date: date, project_name: str | None, confirmation_status: Literal['all', 'confirmed', 'unconfirmed'], page: int, page_size: int, task_id: str | None = None, refresh: bool = False):
        if self.range_report_service is None:
            raise RuntimeError('车间区间报表服务未配置')
        metadata = None
        if self.report_provider is not None and self.report_provider.snapshot_service is not None:
            bundle, metadata = self.report_provider.workshop_source(start_date, end_date, force=refresh)
            records = self.range_report_service.with_workshop_confirmations(bundle.workshop_records)
        else:
            bundle, records = self.range_report_service.workshop_records(start_date, end_date)
        project_names = sorted({row.project_code for row in records if row.project_code})
        records = filter_workshop_records(records, project_code=project_name, task_id=task_id, confirmation_status=confirmation_status)
        analysis_source_version = workshop_analysis_source_version(period_label(start_date, end_date), records)
        worker_summaries = build_worker_work_summaries(records)
        distributions = build_workshop_task_distributions(records)
        top_cut_length_tasks = build_top_cut_length_tasks(records)
        totals = task_period_totals(records)
        trend = _workshop_trend(records)
        confirmed_count = sum(bool(row.confirmed_by) for row in records)
        records = sort_workshop_by_recency(records, self.settings.timezone)
        total = len(records)
        start = (page - 1) * page_size
        visible = records[start:start + page_size]
        return {
            **({'meta': {'report_data': metadata}} if metadata else {}),
            'report': {
                'report_date': start_date.isoformat(), 'period_start': start_date.isoformat(),
                'period_end': end_date.isoformat(), 'scope_machine_no': self.settings.report_machine_no,
                'item_count': total, 'confirmed_count': confirmed_count,
                'cut_length_m': totals['cut_length_m'],
                'work_time_seconds': totals['work_time_seconds'],
                'project_count': len({row.project_code for row in records if row.project_code}),
                'generated_at': to_primitive(bundle.data_updated_at),
            },
            'items': to_primitive(visible),
            'total': total,
            'page': page,
            'page_size': page_size,
            'project_names': project_names,
            'confirmed_count': confirmed_count,
            'trend': trend,
            'worker_summaries': to_primitive(worker_summaries),
            **distributions,
            'top_cut_length_tasks': to_primitive(top_cut_length_tasks),
            'analysis_source_version': analysis_source_version,
        }

    def confirm_task(self, task_id: str, payload: ConfirmSnapshotTaskRequest, user: dict):
        report, records = self._records_for_date(payload.report_date)
        if report is None:
            raise WorkshopTaskNotFoundError('当日车间报表尚未生成')
        if not any((row.task_id == task_id for row in records)):
            raise WorkshopTaskNotFoundError('当日车间报表中没有找到该任务')
        now = datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds')
        confirmation = self.confirmations.confirm_task(task_id=task_id, report_id=report['report_id'], user=user, now=now, snapshot_revision=payload.snapshot_revision)
        return confirmation

    def confirm_tasks(self, payload: ConfirmTasksRequest, user: dict):
        report, records = self._records_for_date(payload.report_date)
        if report is None:
            raise WorkshopTaskNotFoundError('当日车间报表尚未生成')
        available_task_ids = {row.task_id for row in records}
        if any((task_id not in available_task_ids for task_id in payload.task_ids)):
            raise WorkshopTaskNotFoundError('当日车间报表中没有找到部分任务')
        now = datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds')
        confirmations = self.confirmations.confirm_tasks(task_ids=payload.task_ids, report_id=report['report_id'], user=user, now=now, snapshot_revisions=payload.snapshot_revisions)
        return {'items': confirmations, 'confirmed_count': len(confirmations)}

    def revoke_task_confirmation(self, task_id: str, payload: RevokeTaskRequest, user: dict):
        now = datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds')
        audit = self.confirmations.revoke_confirmation(task_id=task_id, report_id=None, user=user, reason=payload.reason, now=now)
        return audit

    def correct_task_confirmation(self, task_id: str, payload: CorrectTaskRequest, admin: dict):
        now = datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec='seconds')
        audit = self.confirmations.correct_confirmation(task_id=task_id, report_id=None, admin=admin, reason=payload.reason, now=now, new_worker_id=payload.worker_id)
        return audit

    def list_confirmation_audits(self, report_date: date | None, task_id: str | None, limit: int):
        report_id = None
        if report_date:
            report = self.reports.get_daily_report(report_date.isoformat())
            if report is None:
                return {'items': []}
            report_id = report['report_id']
        items = self.confirmations.list_confirmation_audits(task_id=task_id, report_id=report_id, limit=limit)
        return {'items': items}
