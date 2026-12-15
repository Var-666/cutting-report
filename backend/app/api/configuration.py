from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.runtime import application_state, request_settings, runtime_state
from app.api.configuration_management import available_configuration, writer
from app.database.business_configuration import ConfigurationRecord, ConfigurationRevisionConflict
from app.models.magic_box import MagicBoxUpdate, MagicBoxView
from app.modules.dispatch.magic_box import MagicBoxConfigurationError
from app.api.auth import require_admin
from app.models.contracts import ApiEnvelope
from app.models.configuration_contracts import (
    AlarmReportConfiguration, ConfigurationDiagnostics, LlmCatalogRequest, LlmConfiguration, LlmConfigurationRequest, LlmModelCatalog,
)
from app.services.llm_configuration import LlmConfigurationService, ModelCatalogError
from psycopg import Error as PostgresError
from app.database.business_configuration import ConfigurationNotInitialized, ConfigurationNotVerified


router = APIRouter(prefix="/api/v1/configuration", tags=["configuration"], dependencies=[Depends(require_admin)])


@router.get("/alarm-reports", response_model=ApiEnvelope[AlarmReportConfiguration])
def get_alarm_report_configuration(request: Request) -> dict:
    with available_configuration():
        config = writer(request).repository.read().configuration
    return {"success": True, "data": {"enabled": config.alarm_report_enabled}, "request_id": request.state.request_id}


@router.put("/alarm-reports", response_model=ApiEnvelope[AlarmReportConfiguration])
def save_alarm_report_configuration(
    payload: AlarmReportConfiguration, request: Request, admin: dict = Depends(require_admin),
) -> dict:
    with available_configuration():
        record = writer(request).save_alarm_reports(payload.enabled, updated_by=admin["user_id"])
    return {"success": True, "data": {"enabled": record.configuration.alarm_report_enabled},
            "request_id": request.state.request_id}


def llm_configuration_service(request: Request) -> LlmConfigurationService:
    return LlmConfigurationService(request_settings(request), application_state(request).configuration_writer)


@router.get("/llm", response_model=ApiEnvelope[LlmConfiguration])
def get_llm_configuration(request: Request, service: LlmConfigurationService = Depends(llm_configuration_service)) -> dict:
    try:
        data = service.configuration()
    except (ConfigurationNotInitialized, ConfigurationNotVerified, PostgresError):
        raise HTTPException(status_code=503, detail="模型配置暂不可用") from None
    except ValueError:
        raise HTTPException(503, '已存模型配置无效，请核对模型地址') from None
    return {"success": True, "data": data, "request_id": request.state.request_id}


@router.put("/llm", response_model=ApiEnvelope[LlmConfiguration])
def save_llm_configuration(payload: LlmConfigurationRequest, request: Request, admin: dict = Depends(require_admin),
                           service: LlmConfigurationService = Depends(llm_configuration_service)) -> dict:
    try:
        data = service.save(payload, updated_by=admin["user_id"])
    except (ConfigurationNotInitialized, ConfigurationNotVerified, PostgresError):
        raise HTTPException(status_code=503, detail="模型配置暂不可用") from None
    except ValueError:
        raise HTTPException(status_code=422, detail="模型配置无效，请检查接口地址、模型与密钥") from None
    return {"success": True, "data": data, "request_id": request.state.request_id}


@router.post("/llm/models", response_model=ApiEnvelope[LlmModelCatalog])
def list_llm_models(payload: LlmCatalogRequest, request: Request,
                    service: LlmConfigurationService = Depends(llm_configuration_service)) -> dict:
    try:
        data = service.models(payload)
    except (ConfigurationNotInitialized, ConfigurationNotVerified, PostgresError):
        raise HTTPException(503, "模型配置暂不可用") from None
    except ModelCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=422, detail="模型配置无效，请检查接口地址、模型与密钥") from None
    return {"success": True, "data": data, "request_id": request.state.request_id}


@router.get("/diagnostics", response_model=None, responses={200: {"model": ApiEnvelope[ConfigurationDiagnostics]}})
def configuration_diagnostics(request: Request) -> dict:
    try:
        worker = application_state(request).worker_status_reader.status()
        data = application_state(request).configuration_diagnostics.report(worker)
    except (OSError, ValueError, RuntimeError, PostgresError):
        # Do not expose parser exceptions, paths, raw inputs or credentials.
        raise HTTPException(status_code=503, detail="配置诊断暂不可用，请稍后重试") from None
    return {"success": True, "data": data, "request_id": request.state.request_id}


def _magic_result(request: Request, record: ConfigurationRecord) -> dict:
    box = record.configuration.magic_box
    view = MagicBoxView(revision=record.revision, gateway=box.gateway if box else '',
                        machine_ips=list(box.machine_ips) if box else [], configured=bool(box),
                        can_import=not box and bool(record.configuration.dispatch_source_key))
    return {'success': True, 'data': view, 'request_id': request.state.request_id}


@router.get('/magic-box', response_model=ApiEnvelope[MagicBoxView])
def get_magic_box(request: Request) -> dict:
    with available_configuration():
        return _magic_result(request, writer(request).repository.read())


@router.put('/magic-box', response_model=ApiEnvelope[MagicBoxView])
def save_magic_box(payload: MagicBoxUpdate, request: Request, admin: dict = Depends(require_admin)) -> dict:
    with available_configuration():
        try:
            record = writer(request).save_magic_box(payload, updated_by=admin['user_id'])
        except ConfigurationRevisionConflict:
            raise HTTPException(409, '配置已变化，请重新读取并核对后保存') from None
        except ValueError:
            raise HTTPException(422, '请核对魔盒配置，首次设置或更换网关时需同时填写 Token 和 Secret') from None
        return _magic_result(request, record)


@router.post('/magic-box/import', response_model=ApiEnvelope[MagicBoxView])
def import_magic_box(request: Request, revision: int, admin: dict = Depends(require_admin)) -> dict:
    with available_configuration():
        graph = runtime_state(request)
        if request.state.configuration_lease.publication.revision != revision or graph.settings.magic_box:
            raise HTTPException(409, '配置已变化或已导入，请重新读取')
        try:
            record = writer(request).import_magic_box(graph.database_sources, graph.settings.dispatch_source_key,
                                                      revision=revision, updated_by=admin['user_id'])
        except ConfigurationRevisionConflict:
            raise HTTPException(409, '配置已变化，请重新读取并核对后导入') from None
        except MagicBoxConfigurationError as exc:
            raise HTTPException(503, str(exc)) from None
        except ValueError:
            raise HTTPException(422, '请核对旧派发数据源或手动填写魔盒配置') from None
        return _magic_result(request, record)
