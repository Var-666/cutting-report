"""Admin projections of the verified, saved configuration, never a running client."""
from contextlib import contextmanager

from fastapi import HTTPException, Request
from psycopg import Error as PostgresError
from pydantic import SecretStr

from app.api.runtime import application_state
from app.database.business_configuration import ConfigurationRecord
from app.database.source_registry import DatabaseSourceRegistry, SourceNotFound
from app.models.database_sources import DatabaseSourceConfig, DatabaseSourceRequest
from app.runtime.database import configured_line_catalog, source_bindings
from app.services.business_configuration_writer import BusinessConfigurationWriter


@contextmanager
def available_configuration():
    try:
        yield
    except (PostgresError, RuntimeError):
        raise HTTPException(503, '已保存的业务配置暂不可用') from None


def writer(request: Request) -> BusinessConfigurationWriter:
    return application_state(request).configuration_writer


def saved_settings(request: Request):
    with available_configuration():
        return writer(request).repository.read_verified_settings()[0]


def saved_registry(request: Request, record: ConfigurationRecord | None = None):
    settings = record.configuration.to_settings(writer(request).repository.deployment) if record else saved_settings(request)
    return DatabaseSourceRegistry.from_json(settings.database_sources_json,
        bindings=source_bindings(settings, configured_line_catalog(settings)))


def probe_source(registry: DatabaseSourceRegistry, payload: DatabaseSourceRequest):
    fields = payload.model_dump(exclude={'password', 'enabled'})
    password = payload.password
    if not password or not password.get_secret_value():
        try:
            password = registry.get(payload.id).password_for(fields, None)
        except SourceNotFound:
            password = None
    config = DatabaseSourceConfig(**fields, password=password or SecretStr(''), enabled=True)
    DatabaseSourceRegistry([config], register=False)
    return config


def receipt():
    return dict(saved=True, restart_required=False, path='postgresql',
                message='配置已保存到 PostgreSQL；各进程按各自的加载进度生效。')
