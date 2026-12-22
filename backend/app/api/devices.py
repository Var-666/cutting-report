from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.route_policy import allows_history, scoped_route
from app.api.auth import require_user
from app.config import Settings
from app.device_config import PublicLineCatalog
from app.models.contracts import ApiEnvelope
from app.api.runtime import runtime_state
from app.runtime.database import DatabaseServices
from app.modules.cutting.runtime import DeviceRuntime
from app.runtime.production_lines import ProductionLineRuntime

router = APIRouter(
    prefix='/api/v1/devices', tags=['devices'], dependencies=[Depends(require_user)],
    route_class=scoped_route('none'),
)


def line_state(request: Request) -> ProductionLineRuntime:
    context = runtime_state(request)
    runtimes = context.lines
    values = request.query_params.getlist('device_id')
    if len(values) != 1 or not values[0]:
        raise HTTPException(status_code=422, detail='必须明确指定唯一的 device_id')
    device_id = values[0]
    runtime = runtimes.get(device_id)
    if runtime is None:
        raise HTTPException(status_code=422, detail='设备不存在或尚未接入')
    if not runtime.config.enabled and not allows_history(request):
        raise HTTPException(status_code=503, detail='产线已停用')
    selected = request.headers.get('X-Production-Line')
    if selected and selected != device_id:
        raise HTTPException(status_code=403, detail='产线上下文与 device_id 不一致')
    return runtime


def device_state(request: Request) -> DeviceRuntime:
    try:
        return line_state(request).cutting()
    except ValueError:
        raise HTTPException(status_code=403, detail='当前产线不支持切割业务') from None


def uses_snapshot_queue(request: Request) -> bool:
    snapshots = device_state(request).report_provider.snapshot_service
    return snapshots is not None and snapshots.coordination is not None


def device_settings(request: Request) -> Settings:
    return device_state(request).settings


@router.get('', response_model=ApiEnvelope[PublicLineCatalog])
def list_devices(request: Request, include_lines: bool = False, user: dict = Depends(require_user),
                 context: DatabaseServices = Depends(runtime_state)) -> dict[str, Any]:
    from app.runtime.production_lines import registered_lines
    items = [item for item in registered_lines(context) if (include_lines and user['role'] in {'admin', 'member'})
             or (item['type'] == 'cutting' and item['enabled'])]
    return {'success': True, 'data': {'default_device_id': context.catalog.default_line_id or '', 'items': items},
            'request_id': request.state.request_id}
