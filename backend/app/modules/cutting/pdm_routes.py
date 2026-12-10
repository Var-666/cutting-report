# pyright: strict

from typing import Annotated

from fastapi.exceptions import HTTPException
from fastapi.routing import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.requests import Request

from app.api.runtime import application_state, runtime_state
from app.api.workloads import query_requests
from app.database.pdm_catalog import CatalogSnapshotConflict, PostgresPdmCatalogRepository
from app.database.source_registry import SourceNotFound
from app.database.sqlserver import LegacySqlServerQueryError, SqlServerConfigurationError, sqlserver_driver_errors
from app.models.contracts import ApiEnvelope
from app.modules.dispatch.contracts import PdmProcessingStatusItem
from app.modules.cutting.pdm_catalog import PdmCatalogValidationError, update_catalog_files
from app.modules.cutting.pdm_catalog_contracts import PdmCatalogFilesReceipt, PdmCatalogFilesRequest


router = APIRouter(prefix='/api/v1/integrations/pdm', tags=['pdm-integration'])


@query_requests.route(router.patch(
    '/files', response_model=ApiEnvelope[PdmCatalogFilesReceipt],
    responses={
        409: {'description': 'Catalog, file version or dispatch conflict'},
        503: {'description': 'PDM project source unavailable'},
    },
))
def catalog_files(payload: PdmCatalogFilesRequest, request: Request) -> ApiEnvelope[PdmCatalogFilesReceipt]:
    context = runtime_state(request)
    repository = PostgresPdmCatalogRepository(context.settings, application_state(request).database)
    try:
        receipt = update_catalog_files(repository, payload, context.database_sources)
    except CatalogSnapshotConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except PdmCatalogValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (SourceNotFound, SqlServerConfigurationError, LegacySqlServerQueryError, *sqlserver_driver_errors()) as error:
        raise HTTPException(status_code=503, detail='无法读取 PDM 项目信息') from error
    return ApiEnvelope[PdmCatalogFilesReceipt](success=True, data=receipt, request_id=request.state.request_id)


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
