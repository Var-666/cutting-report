# pyright: strict

from typing import Annotated

from fastapi.routing import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.requests import Request

from app.api.route_policy import scoped_route
from app.api.runtime import runtime_state
from app.api.workloads import query_requests
from app.models.contracts import ApiEnvelope
from app.modules.dispatch.contracts import PdmProcessingStatusItem


router = APIRouter(
    prefix='/api/v1/integrations/pdm', tags=['pdm-integration'],
    route_class=scoped_route('none'),
)


class ProcessingStatusRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_names: list[Annotated[str, StringConstraints(min_length=1, max_length=255)]] = Field(min_length=1, max_length=100)

    @field_validator('file_names')
    @classmethod
    def validate_file_names(cls, file_names: list[str]) -> list[str]:
        for name in file_names:
            stem, separator, extension = name.rpartition('.')
            if (not separator or not stem.strip() or not extension.strip() or name != name.strip()
                    or any(char in '/\\' or ord(char) < 32 or ord(char) == 127 for char in name)):
                raise ValueError('A file name with an extension is required')
        return file_names


@query_requests.route(router.post(
    '/processing-status', response_model=ApiEnvelope[list[PdmProcessingStatusItem]],
    response_model_exclude_unset=True,
))
def processing_status(payload: ProcessingStatusRequest, request: Request) -> ApiEnvelope[list[PdmProcessingStatusItem]]:
    results = runtime_state(request).cutting_dispatch.processing_status(payload.file_names)
    return ApiEnvelope[list[PdmProcessingStatusItem]](success=True, data=results, request_id=request.state.request_id)
