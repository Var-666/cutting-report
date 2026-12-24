"""HTTP adaptation for shared statistics reads; business providers own the payload."""
from typing import Protocol

from fastapi import HTTPException

from app.database.sqlserver import SqlServerConfigurationError
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshRejected, SnapshotRefreshFailed


SNAPSHOT_ERRORS = (SnapshotRefreshBusy, SnapshotRefreshRejected, SnapshotRefreshFailed)


def snapshot_http_error(exc: SnapshotRefreshBusy | SnapshotRefreshRejected | SnapshotRefreshFailed, *,
                        retry_after: int = 1, failure_detail: str | None = None,
                        extra_error_header: str | None = None) -> HTTPException:
    detail = str(exc)
    if isinstance(exc, SnapshotRefreshBusy):
        headers = {'Retry-After': str(retry_after), 'X-Report-Error': 'snapshot_refresh_busy'}
    elif isinstance(exc, SnapshotRefreshRejected):
        headers = {'X-Report-Error': 'snapshot_queue_full'}
    else:
        headers = {'X-Report-Error': 'source_unavailable'}
        if failure_detail is not None:
            detail = failure_detail
    if extra_error_header:
        headers[extra_error_header] = headers['X-Report-Error']
    return HTTPException(status_code=503, detail=detail, headers=headers)


class StatisticsPageProvider(Protocol):
    def page(self, report_type: str, query: dict, *, force: bool = False) -> dict: ...


def statistics_page(provider: StatisticsPageProvider, report_type: str, query: dict, *, refresh: bool = False) -> dict:
    try:
        return provider.page(report_type, query, force=refresh)
    except SNAPSHOT_ERRORS as exc:
        raise snapshot_http_error(exc) from None
    except SqlServerConfigurationError:
        raise HTTPException(status_code=503, detail='统计数据源暂不可用') from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
