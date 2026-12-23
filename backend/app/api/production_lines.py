from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.route_policy import scoped_route
from app.api.validation import Validation
from app.api.auth import require_admin
from app.api.configuration_management import available_configuration, writer
from app.database.business_configuration import ConfigurationRecord, ConfigurationRevisionConflict
from app.device_config import PublicLineCatalog, ProductionLineCatalog
from app.models.contracts import ApiEnvelope
from app.runtime.database import configured_line_catalog
from app.runtime.production_lines import catalog_items


router = APIRouter(
    prefix='/api/v1/production-lines', tags=['production-lines'], dependencies=[Depends(require_admin)],
    route_class=scoped_route('none', validation=Validation.CONFIGURATION),
)


class EditableLineCatalog(PublicLineCatalog):
    revision: int
    catalog: ProductionLineCatalog


def _result(request: Request, record: ConfigurationRecord):
    # Compatibility listing includes inferred lines; editable catalog only contains saved definitions.
    public = configured_line_catalog(record.configuration.to_settings(writer(request).repository.deployment))
    return {'success': True, 'data': {'default_device_id': public.default_line_id or '',
            'items': catalog_items(public), 'catalog': record.configuration.production_lines, 'revision': record.revision},
            'request_id': getattr(request.state, 'request_id', '')}


@router.get('', response_model=ApiEnvelope[EditableLineCatalog])
def production_lines(request: Request):
    with available_configuration():
        return _result(request, writer(request).repository.read())


@router.put('', response_model=ApiEnvelope[EditableLineCatalog], responses={409: {'description': '目录版本已变化，请重新加载'}})
def save_production_lines(payload: ProductionLineCatalog, request: Request, expected_revision: int = Query(ge=1),
                          admin: dict = Depends(require_admin)):
    with available_configuration():
        try:
            record = writer(request).save_lines(payload, expected_revision=expected_revision, updated_by=admin['user_id'])
        except ConfigurationRevisionConflict:
            raise HTTPException(409, '配置已被更新，请重新读取目录，核对改动后再保存') from None
        except ValueError:
            raise HTTPException(422, '产线目录或绑定无效，请核对稳定 ID、设备范围、引擎及来源启用状态') from None
    return _result(request, record)
