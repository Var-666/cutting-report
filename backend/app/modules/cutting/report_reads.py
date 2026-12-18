"""HTTP adaptation for shared statistics reads; business providers own the payload."""
from fastapi import HTTPException, Request

from app.api.devices import device_state
from app.database.sqlserver import SqlServerConfigurationError
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshRejected, SnapshotRefreshFailed


SNAPSHOT_ERRORS = (SnapshotRefreshBusy, SnapshotRefreshRejected, SnapshotRefreshFailed)


def snapshot_http_error(exc: SnapshotRefreshBusy | SnapshotRefreshRejected | SnapshotRefreshFailed) -> HTTPException:
    if isinstance(exc, SnapshotRefreshBusy):
        headers = {'Retry-After': '5', 'X-Report-Error': 'snapshot_refresh_busy'}
    elif isinstance(exc, SnapshotRefreshRejected):
        headers = {'X-Report-Error': 'snapshot_queue_full'}
    else:
        headers = {'X-Report-Error': 'source_unavailable'}
    return HTTPException(status_code=503, detail=str(exc), headers=headers)


def uses_snapshot_queue(request: Request) -> bool:
    snapshots = device_state(request).report_provider.snapshot_service
    return snapshots is not None and snapshots.coordination is not None


def statistics_page(request: Request, report_type: str, query: dict, *, refresh: bool = False) -> dict | None:
    provider = device_state(request).report_provider
    if provider.snapshot_service is None:
        return None
    try:
        return provider.page(report_type, query, force=refresh)
    except SNAPSHOT_ERRORS as exc:
        raise snapshot_http_error(exc) from None
    except SqlServerConfigurationError:
        raise HTTPException(status_code=503, detail='统计数据源暂不可用') from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
