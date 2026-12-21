# pyright: strict

from fastapi.exceptions import HTTPException
from fastapi.routing import APIRouter
from starlette.requests import Request

from app.api.route_policy import scoped_route
from app.api.runtime import application_state, request_settings
from app.api.workloads import query_requests
from app.database.pdm_catalog import CatalogSnapshotConflict, PostgresPdmCatalogRepository
from app.models.contracts import ApiEnvelope
from app.modules.pdm.catalog import PdmCatalogValidationError, update_catalog_files
from app.modules.pdm.catalog_contracts import PdmCatalogFilesReceipt, PdmCatalogFilesRequest


router = APIRouter(
    prefix='/api/v1/integrations/pdm', tags=['pdm-integration'],
    route_class=scoped_route('none'),
)


@query_requests.route(router.patch(
    '/files', response_model=ApiEnvelope[PdmCatalogFilesReceipt],
    responses={409: {'description': 'Catalog, file version or dispatch conflict'}},
))
def catalog_files(payload: PdmCatalogFilesRequest, request: Request) -> ApiEnvelope[PdmCatalogFilesReceipt]:
    repository = PostgresPdmCatalogRepository(request_settings(request), application_state(request).database)
    try:
        receipt = update_catalog_files(repository, payload)
    except CatalogSnapshotConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except PdmCatalogValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return ApiEnvelope[PdmCatalogFilesReceipt](success=True, data=receipt, request_id=request.state.request_id)
