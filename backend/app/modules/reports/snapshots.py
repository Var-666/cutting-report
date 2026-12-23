"""L1 -> PostgreSQL -> provider, with cross-process singleflight and stale-while-refresh."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import logging
from time import monotonic, sleep, time
from typing import Callable, Generic, TypeVar
from zoneinfo import ZoneInfo

from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshot, ReportSnapshotRepository, fingerprint
from app.modules.reports.cache_revision import CacheRevision
from app.core.process_lock import FileLock
from app.modules.reports.query_cache import QueryCache
from app.modules.reports.cache_policy import report_ttl
from app.core.operations_logging import data_quality
from app.core.report_deadline import ensure_time_remaining
from app.core.request_cancellation import SqlRequestCancelled, current_request_id, sql_request_cancellations


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.report_snapshots')


class SnapshotRefreshBusy(RuntimeError):
    pass


class SnapshotRefreshRejected(RuntimeError):
    pass


class SnapshotRefreshFailed(RuntimeError):
    pass


Payload = TypeVar('Payload')


@dataclass
class ReportData(Generic[Payload]):
    payload: Payload
    meta: dict


@dataclass(frozen=True)
class SnapshotPair:
    """Two views of one source read, published together with the same timestamps."""
    primary: dict
    related_key: ReportKey
    related: dict


@dataclass(frozen=True)
class _SnapshotPolicy:
    ttl: int
    unified: bool
    midnight_zone: str | None
    force: bool
    background: bool
    background_only: bool
    requested_at: float

    def effective(self, record: ReportSnapshot) -> ReportSnapshot:
        if self.unified and record.expires_at >= record.refreshed_at:
            record = replace(record, expires_at=record.refreshed_at + timedelta(seconds=max(1, self.ttl)))
        if self.midnight_zone is not None:
            local = record.refreshed_at.astimezone(ZoneInfo(self.midnight_zone))
            if record.key.period_end >= local.date().isoformat():
                midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
                record = replace(record, expires_at=min(record.expires_at, midnight))
        return record

    def reusable(self, record: ReportSnapshot, now: datetime, *, after_lock: bool = False) -> bool:
        if record.expires_at <= now:
            return False
        if not self.force or (self.background and not self.background_only):
            return True
        # Forced foreground reads may join a refresh only after acquiring the lock.
        return (after_lock or self.background) and record.refreshed_at.timestamp() >= self.requested_at


def observe_report_snapshot(*, line_id, source_id, report_type, start, end, scope, data_as_of, stale, failed=False):
    if failed:
        state = 'refresh_failed'
        level = logging.ERROR if stale else logging.WARNING
        message = '报表快照已过期且刷新未成功' if stale else '报表刷新未成功，仍在使用有效快照'
    elif stale:
        state, level, message = 'stale', logging.WARNING, '报表正在使用已过期的数据快照'
    else:
        state, level, message = 'verified', logging.INFO, '同一报表范围已取得有效快照'
    data_quality(logger, 'REPORT_SNAPSHOT_DATA_QUALITY', message, scope=scope, level=level, state=state,
                 line_id=line_id, source_id=source_id, stage=report_type,
                 period_start=start, period_end=end, data_as_of=data_as_of)


class ReportSnapshotService:
    def __init__(self, settings, repository: ReportSnapshotRepository, coordination=None,
                 *, unavailable_errors: tuple[type[Exception], ...] = (ConnectionError,)) -> None:
        self.settings = settings
        self.repository = repository
        self.coordination = coordination
        self.unavailable_errors = unavailable_errors
        self.revision = CacheRevision(settings, 'report-snapshots')
        self._cache = QueryCache[ReportSnapshot | None](limit=16)
        identity = sha256(settings.device_id.encode()).hexdigest()[:24]
        self.lock_path = settings.data_dir / '.coordination' / f'report-snapshot-{identity}.lock'

    @staticmethod
    def task_payload(key: ReportKey) -> dict:
        return {'report_type': key.report_type,
                'query': {'start': key.period_start, 'end': key.period_end, **key.filters},
                'source_fingerprint': key.source_fingerprint}

    def invalidate(self, source_fingerprint: str, report_types: tuple[str, ...], *,
                   start: date | None = None, end: date | None = None) -> None:
        self.repository.invalidate(self.settings.device_id, source_fingerprint, report_types,
                                   start=start.isoformat() if start is not None else None,
                                   end=end.isoformat() if end is not None else None)
        self.revision.publish()

    def _get(self, key: ReportKey) -> tuple[ReportSnapshot | None, str]:
        started = monotonic()
        source = 'cache'
        def read():
            nonlocal source
            source = 'snapshot'
            return self.repository.get(key)
        record = self._cache.read((*key.values, self.revision.version()), read,
                                  ttl=max(0, min(30, self.settings.report_data_cache_seconds)))
        logger.info('report snapshot lookup line=%s report_type=%s start=%s end=%s source=%s hit=%s elapsed_ms=%d',
                    key.line_id, key.report_type, key.period_start, key.period_end, source,
                    record is not None, round((monotonic() - started) * 1000))
        # The record stays read-only; _result copies the payload once at the return boundary.
        return record, source

    def _result(self, snapshot: ReportSnapshot, source: str, *, refreshing: bool = False, error: bool = False,
                project: Callable[[dict], dict] | None = None) -> ReportData[dict]:
        stale = snapshot.expires_at <= datetime.now(timezone.utc)
        key = snapshot.key
        if stale or error or source == 'database':
            observe_report_snapshot(line_id=key.line_id, source_id=key.source_fingerprint, report_type=key.report_type,
                                    start=key.period_start, end=key.period_end, scope=key.values,
                                    data_as_of=snapshot.data_as_of.isoformat(), stale=stale, failed=error)
        # Storage checksum; providers retain their own public report/AI version.
        return ReportData(deepcopy(project(snapshot.payload) if project is not None else snapshot.payload), {
            'line_id': snapshot.key.line_id, 'report_type': snapshot.key.report_type,
            'data_version': snapshot.data_version, 'data_as_of': snapshot.data_as_of.isoformat(),
            'refreshed_at': snapshot.refreshed_at.isoformat(), 'expires_at': snapshot.expires_at.isoformat(),
            'source': source, 'stale': stale,
            'refreshing': refreshing, 'refresh_failed': error,
        })

    def peek(self, key: ReportKey, *, since: float = 0) -> dict | None:
        """Only reuse a fresh local result. Never schedule work or open a source connection."""
        record, _ = self._get(key)
        if record is None or record.refreshed_at.timestamp() < since:
            return None
        now = datetime.now(timezone.utc)
        ttl = report_ttl(self.settings, key.period_end or None)
        if record.expires_at <= now or record.refreshed_at + timedelta(seconds=ttl) <= now:
            return None
        return deepcopy(record.payload)

    def read_version(self, key: ReportKey, version: str, project: Callable[[dict], dict]) -> ReportData[dict] | None:
        record, source = self._get(key)
        if record is None or record.data_version != version:
            return None
        refreshing, failed = self.coordination.snapshot_refresh_status(key.line_id, self.task_payload(key)) if self.coordination else (False, False)
        return self._result(record, source, refreshing=refreshing, error=failed, project=project)

    def read(self, key: ReportKey, load: Callable[[], dict | SnapshotPair], *, ttl: int | None = None, force: bool = False,
             requested_at: float | None = None, background: bool = False, background_only: bool = False,
             expire_at_midnight: bool = False, project: Callable[[dict], dict] | None = None) -> ReportData[dict]:
        policy = _SnapshotPolicy(
            ttl=report_ttl(self.settings, key.period_end or None) if ttl is None else ttl,
            unified=ttl is None, midnight_zone=self.settings.timezone if expire_at_midnight else None,
            force=force, background=background, background_only=background_only,
            requested_at=time() if requested_at is None else requested_at,
        )
        record, source = self._get(key)
        if record is not None:
            record = policy.effective(record)
        now = datetime.now(timezone.utc)
        if background_only and not background and self.coordination:
            return self._queued_read(key, record, source, force, now, project)
        payload = self.task_payload(key)
        refreshing, failed = self.coordination.snapshot_refresh_status(key.line_id, payload) if self.coordination else (False, False)
        if record and policy.reusable(record, now):
            return self._result(record, source, refreshing=refreshing, error=failed, project=project)
        # Stale statistics are read-only; detail queries and all writes keep their own live validation.
        fallback = record if record and now - record.expires_at <= timedelta(seconds=max(1, self.settings.leadership_report_history_cache_seconds)) else None
        if fallback and not force and not background and self.coordination:
            self.coordination.request_snapshot_refresh(key.line_id, payload)
            refreshing, failed = self.coordination.snapshot_refresh_status(key.line_id, payload)
            return self._result(fallback, source, refreshing=refreshing, error=failed, project=project)
        return self._refresh(key, load, policy, None if background else fallback, source, project)

    def _queued_read(
        self, key: ReportKey, record: ReportSnapshot | None, source: str, force: bool,
        now: datetime, project: Callable[[dict], dict] | None,
    ) -> ReportData[dict]:
        assert self.coordination is not None
        payload = self.task_payload(key)
        refreshing, failed = self.coordination.snapshot_refresh_status(key.line_id, payload, prioritize=record is None or force)
        if failed and not refreshing and not force:
            if record:
                return self._result(record, source, refreshing=refreshing, error=True, project=project)
            raise SnapshotRefreshFailed('统计刷新失败，请手动重试')
        if (not refreshing or force and failed) and (force or record is None or record.expires_at <= now):
            self.coordination.request_snapshot_refresh(key.line_id, payload, **({'retry_failed': True} if force else {}))
            refreshing, failed = self.coordination.snapshot_refresh_status(key.line_id, payload)
        if record:
            return self._result(record, source, refreshing=refreshing, error=failed or (force or record.expires_at <= now) and not refreshing, project=project)
        if not refreshing:
            raise SnapshotRefreshRejected('后台刷新队列已满，请稍后重试')
        raise SnapshotRefreshBusy('报表数据正在后台准备，完成后自动显示')

    @staticmethod
    def _acquire(lock: FileLock, *, can_fallback: bool) -> bool:
        started = monotonic()
        while not lock.acquire(blocking=False):
            ensure_time_remaining()
            if sql_request_cancellations.is_cancelled(current_request_id.get()):
                raise SqlRequestCancelled('报表查询已取消')
            if can_fallback:
                return False
            if monotonic() - started >= 5:
                raise SnapshotRefreshBusy('统计正在生成，请稍后重试')
            sleep(0.05)
        return True

    def _refresh(
        self, key: ReportKey, load: Callable[[], dict | SnapshotPair], policy: _SnapshotPolicy,
        fallback: ReportSnapshot | None, source: str, project: Callable[[dict], dict] | None,
    ) -> ReportData[dict]:
        lock = FileLock(self.lock_path)
        if not self._acquire(lock, can_fallback=fallback is not None):
            assert fallback is not None
            return self._result(fallback, source, refreshing=True, project=project)
        try:
            # Re-read after the OS lock: Web and Worker share the same singleflight.
            latest = self.repository.get(key)
            if latest is not None:
                latest = policy.effective(latest)
            now = datetime.now(timezone.utc)
            if latest and policy.reusable(latest, now, after_lock=True):
                return self._result(latest, 'snapshot', project=project)
            data_as_of = now
            try:
                result = load()
            except self.unavailable_errors:
                if fallback:
                    return self._result(fallback, source, error=True, project=project)
                raise
            snapshot = self._publish(key, result, data_as_of, policy)
            return self._result(snapshot, 'database', project=project)
        finally:
            lock.release()

    def _publish(
        self, key: ReportKey, result: dict | SnapshotPair, data_as_of: datetime, policy: _SnapshotPolicy,
    ) -> ReportSnapshot:
        refreshed_at = datetime.now(timezone.utc)
        primary = result.primary if isinstance(result, SnapshotPair) else result
        snapshot = ReportSnapshot(key, primary, fingerprint(primary), data_as_of, refreshed_at,
                                  refreshed_at + timedelta(seconds=max(1, policy.ttl)))
        snapshot = policy.effective(snapshot)
        if isinstance(result, SnapshotPair):
            other = result.related_key
            if (other.line_id, other.source_fingerprint, other.period_start, other.period_end, other.access_scope) != (
                    key.line_id, key.source_fingerprint, key.period_start, key.period_end, key.access_scope):
                raise ValueError('关联快照的范围或来源不一致')
            self.repository.save_many(snapshot, replace(snapshot, key=other, payload=result.related,
                                                        data_version=fingerprint(result.related)))
        else:
            self.repository.save(snapshot)
        self.revision.publish()
        return snapshot
