from fastapi.exceptions import HTTPException
from fastapi.param_functions import Depends
from fastapi.routing import APIRouter
from starlette.requests import Request

from app.api.devices import device_state, device_settings
from app.api.auth import require_admin
from app.models.conditions import ConditionError
from app.services.condition_service import schema_for


router = APIRouter(prefix="/api/v1/conditions", tags=["conditions"], dependencies=[Depends(require_admin)])


router.dependencies.append(Depends(device_state))


@router.get("/{dataset}/schema")
def condition_schema(dataset: str, request: Request):
    try:
        data = schema_for(dataset, device_settings(request))
    except ConditionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return {"success": True, "data": data, "request_id": request.state.request_id}
