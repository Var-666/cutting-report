from typing import Annotated

from fastapi.exceptions import HTTPException
from fastapi.routing import APIRouter
from starlette.requests import Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.api.runtime import application_state, request_settings, runtime_state
from app.api.workloads import query_requests
from app.database.pdm_catalog import CatalogSnapshotConflict, CatalogSnapshotOmission, PostgresPdmCatalogRepository
from app.models.contracts import ApiEnvelope
from app.modules.dispatch.contracts import PdmProcessingStatusItem
from app.modules.cutting.pdm_catalog import PdmCatalogValidationError, publish_catalog_snapshot, update_catalog_files
from app.modules.cutting.pdm_catalog_contracts import (
    PdmCatalogFilesReceipt, PdmCatalogFilesRequest, PdmCatalogSnapshotReceipt, PdmCatalogSnapshotRequest,
)


router = APIRouter(prefix='/api/v1/integrations/pdm', tags=['pdm-integration'])


@query_requests.route(router.post(
    '/catalog-snapshots', response_model=ApiEnvelope[PdmCatalogSnapshotReceipt],
))
def catalog_snapshots(payload: PdmCatalogSnapshotRequest, request: Request) -> dict:
    state = application_state(request)
    repository = PostgresPdmCatalogRepository(request_settings(request), state.database)
    try:
        receipt = publish_catalog_snapshot(repository, payload)
    except CatalogSnapshotConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (PdmCatalogValidationError, CatalogSnapshotOmission) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    state.database_runtime.activate_pdm_catalog(state.database)
    return {'success': True, 'data': receipt, 'request_id': request.state.request_id}


@query_requests.route(router.patch(
    '/files', response_model=ApiEnvelope[PdmCatalogFilesReceipt],
    responses={409: {'description': 'Revision, file version or dispatch conflict'}},
))
def catalog_files(payload: PdmCatalogFilesRequest, request: Request) -> dict:
    repository = PostgresPdmCatalogRepository(request_settings(request), application_state(request).database)
    try:
        receipt = update_catalog_files(repository, payload)
    except CatalogSnapshotConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except PdmCatalogValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {'success': True, 'data': receipt, 'request_id': request.state.request_id}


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
def processing_status(payload: ProcessingStatusRequest, request: Request) -> dict:
    results = runtime_state(request).cutting_dispatch.processing_status(payload.file_names)
    return {'success': True, 'data': results, 'request_id': request.state.request_id}
