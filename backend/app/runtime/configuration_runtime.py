"""Opt-in, process-local publication. This module does not install a role or a poll timer."""
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from datetime import datetime, timezone
from dataclasses import dataclass, field, replace
from threading import Lock
from time import monotonic
from types import MappingProxyType

from psycopg import Error as PostgresError

from app.config import ENV_FIELDS, Settings
from app.core.sql_capacity import SqlCapacity
from app.database.business_configuration import BusinessConfigurationRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.postgres import PostgresDatabase
from app.database.source_registry import DatabaseSourceRegistry
from app.deployment_configuration import DeploymentConfiguration
from app.device_config import ProductionLineCatalog
from app.models.business_configuration import BusinessConfiguration, STRUCTURED_SETTINGS
from app.models.database_sources import SOURCE_CONFIGS
from app.modules.automation.runtime import HOT_SETTINGS, validate_automation_settings
from app.runtime.configuration import VerifiedConfigurationSnapshot
from app.runtime.database import DATABASE_FIELDS, DatabaseServices, configured_line_catalog, source_bindings, validate_sources


@dataclass(frozen=True, slots=True)
class ConfigurationPublication:
    services: DatabaseServices = field(repr=False)
    automation_settings: Settings = field(repr=False)
    revision: int
    effective_sources: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class ConfigurationStatus:
    target_revision: int
    hot_revision: int
    restart_required_fields: frozenset[str]
    error: str | None = None
    loaded_at: str = ""
    hot_loaded_at: str = ""


@dataclass(slots=True)
class _Generation:
    value: ConfigurationPublication
    users: int = 0
    retired: bool = False


@dataclass(slots=True)
class OperationLease:
    runtime: "ConfigurationRuntime"
    generation: _Generation = field(repr=False)
    publication: ConfigurationPublication = field(repr=False)

    released: bool = False

    def release(self) -> None:
        self.runtime.release_lease(self)


_bound: ContextVar[OperationLease | None] = ContextVar('configuration_operation', default=None)


def bound_lease() -> OperationLease | None:
    return _bound.get()


Build = Callable[[DatabaseServices, Settings, ProductionLineCatalog, DatabaseSourceRegistry], DatabaseServices]


def _validate_target(database: PostgresDatabase, deployment: DeploymentConfiguration, initial: Settings) -> None:
    identity = (deployment.postgres_host, deployment.postgres_port, deployment.postgres_database)
    if (deployment.postgres_user != 'cutting_app' or database.settings.postgres_user != deployment.postgres_user
            or initial.postgres_user != deployment.postgres_user or database.identity != identity
            or (initial.postgres_host, initial.postgres_port, initial.postgres_database) != identity):
        raise ValueError('初始快照与普通应用状态库不一致')


_HOT_FIELDS = DATABASE_FIELDS | {name for name, _ in HOT_SETTINGS.values()}
_COLD_FIELDS = {STRUCTURED_SETTINGS.get(key, key) for key in BusinessConfiguration.model_fields} - _HOT_FIELDS


def _provider_matches(current: Settings, target: Settings) -> bool:
    return ((target.llm_enabled, target.llm_base_url.rstrip('/'), target.llm_api_key)
            == (current.llm_enabled, current.llm_base_url.rstrip('/'), current.llm_api_key))


def _restart_fields(current: Settings, target: Settings, capacity: SqlCapacity) -> frozenset[str]:
    pending = {name for name in _COLD_FIELDS if getattr(current, name) != getattr(target, name)}
    if not _provider_matches(current, target) and current.llm_model != target.llm_model:
        pending.add('llm_model')
    if capacity.requires_restart(SOURCE_CONFIGS.validate_json(target.database_sources_json)):
        pending.add('database_sources_json')
    return frozenset(pending)


def _effective(current: Settings, target: Settings) -> Settings:
    changes = {name: getattr(target, name) for name in _HOT_FIELDS}
    if not _provider_matches(current, target):
        changes['llm_model'] = current.llm_model
    result = replace(current, **changes)
    validate_automation_settings(result)
    return result


class ConfigurationRuntime:
    """Owns the supplied service graph (not its PostgreSQL pool); callers lease graphs for whole operations."""
    def __init__(self, database: PostgresDatabase, deployment: DeploymentConfiguration,
                 initial: VerifiedConfigurationSnapshot, services: DatabaseServices, build: Build, *,
                 clock: Callable[[], float] = monotonic) -> None:
        _validate_target(database, deployment, initial.settings)
        if services.settings != initial.settings:
            raise ValueError('初始服务图与已核验配置不一致')
        self._database = database
        self._deployment = deployment
        self._current = _Generation(ConfigurationPublication(services, initial.settings, initial.revision, initial.settings.origin.sources))
        self._build = build
        self._clock = clock
        self._next_check = float('-inf')
        self._busy = self._closed = False
        self._polling = True
        self._lock = Lock()
        stamp = datetime.now(timezone.utc).isoformat()
        self._status = ConfigurationStatus(initial.revision, initial.revision, frozenset(), loaded_at=stamp, hot_loaded_at=stamp)
        self._users = 0
        self._on_drained: Callable[[], None] | None = None

    def inspect(self) -> tuple[ConfigurationPublication, ConfigurationStatus]:
        with self._lock:
            return self._current.value, self._status

    def heartbeat(self) -> dict[str, str | int]:
        publication, status = self.inspect()
        return {
            'load_state': 'abnormal' if status.error else 'healthy',
            'processed_revision': publication.revision,
        }

    def bound(self) -> OperationLease | None:
        lease = _bound.get()
        return lease if lease and lease.runtime is self else None

    def release_lease(self, lease: OperationLease) -> None:
        with self._lock:
            if lease.released:
                return
            lease.released = True
        self._release(lease.generation)

    def reserve(self, parent: OperationLease | None = None) -> OperationLease:
        with self._lock:
            if self._closed and parent is None:
                raise RuntimeError('配置观察器已关闭')
            if parent is not None and (parent.runtime is not self or parent.released):
                raise RuntimeError('配置租约无效')
            generation = parent.generation if parent else self._current
            generation.users += 1
            self._users += 1
            return OperationLease(self, generation, parent.publication if parent else generation.value)

    @contextmanager
    def bind(self, lease: OperationLease) -> Iterator[ConfigurationPublication]:
        token = _bound.set(lease)
        try:
            yield lease.publication
        finally:
            _bound.reset(token)

    @contextmanager
    def operation(self, *, fresh: bool = False) -> Iterator[ConfigurationPublication]:
        parent = None if fresh else self.bound()
        if parent is None:
            self.poll()
        lease = self.reserve(parent)
        try:
            with self.bind(lease):
                yield lease.publication
        finally:
            lease.release()

    def activate_pdm_catalog(self) -> None:
        with self._lock:
            graph = self._current.value.services
            if graph.file_downloads.pdm.mode == 'postgres':
                return
            pdm = PostgresPdmCatalogRepository(graph.settings, self._database)
            files = copy(graph.file_downloads)
            files.pdm = pdm
            dispatch = copy(graph.cutting_dispatch)
            dispatch.pdm, dispatch.downloads = pdm, files
            self._current.value = replace(self._current.value, services=replace(graph, file_downloads=files, cutting_dispatch=dispatch))


    @property
    def status(self) -> ConfigurationStatus:
        with self._lock:
            return self._status

    @property
    def error(self) -> str | None:
        return self.status.error

    @classmethod
    def from_snapshot(cls, database: PostgresDatabase, deployment: DeploymentConfiguration,
                      initial: VerifiedConfigurationSnapshot, *, clock: Callable[[], float] = monotonic):
        from app.runtime.configuration_services import build_configuration_services
        settings = initial.settings
        _validate_target(database, deployment, settings)
        catalog = configured_line_catalog(settings)
        sources = DatabaseSourceRegistry.from_json(settings.database_sources_json, bindings=source_bindings(settings, catalog),
                                                   capacity=SqlCapacity(settings))
        try:
            validate_sources(settings, catalog, sources)
            build = build_configuration_services(database)
            return cls(database, deployment, initial, build(None, settings, catalog, sources), build, clock=clock)
        except BaseException:
            sources.close()
            raise

    def _release(self, generation: _Generation) -> None:
        with self._lock:
            generation.users -= 1
            last = generation.retired and generation.users == 0
        try:
            if last:
                generation.value.services.database_sources.close()
        finally:
            with self._lock:
                self._users -= 1
                drained = self._on_drained if self._closed and self._users == 0 else None
                if drained:
                    self._on_drained = None
            if drained:
                drained()

    @contextmanager
    def acquire(self) -> Iterator[ConfigurationPublication]:
        lease = self.reserve()
        try:
            yield lease.publication
        finally:
            lease.release()

    def close(self, on_drained: Callable[[], None] | None = None) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._on_drained = on_drained
            generation = self._current
            generation.retired = True
            generation.users += 1
            self._users += 1
        self._release(generation)

    def _changed(self, previous: int, latest_verified: int) -> VerifiedConfigurationSnapshot | None:
        with self._database.connect(repeatable_read=True) as connection:
            row = connection.execute('SELECT revision, verified_at FROM app_state.business_configuration WHERE singleton=1').fetchone()
            if not row or row['verified_at'] is None or row['revision'] < latest_verified:
                raise ValueError('配置版本不可用')
            if row['revision'] == previous:
                return None
            repo = BusinessConfigurationRepository(self._database, connection=connection, deployment=self._deployment)
            settings, revision = repo.read_verified_settings()
            if revision != row['revision']:
                raise ValueError('配置版本不一致')
            return VerifiedConfigurationSnapshot(settings, revision)

    def stop_polling(self) -> None:
        with self._lock:
            self._polling = False

    def poll(self) -> int:
        with self._lock:
            old = self._current
            now = self._clock()
            if self._closed or not self._polling or self._busy or now < self._next_check:
                return old.value.revision
            self._busy = True
            self._next_check = now + 5
            self._users += 1
            old.users += 1
            latest_verified = self._status.target_revision
        candidate = None
        try:
            target = self._changed(old.value.revision, latest_verified)
            with self._lock:
                if not self._polling or self._closed:
                    return old.value.revision
            if target is not None:
                previous = old.value.services
                pending = _restart_fields(previous.settings, target.settings, previous.database_sources.capacity)
                with self._lock:
                    self._status = replace(self._status, target_revision=target.revision, restart_required_fields=pending)
                settings = _effective(previous.settings, target.settings)
                sources = dict(old.value.effective_sources)
                for name, spec in ENV_FIELDS.items():
                    key = spec.metadata['env']
                    if getattr(settings, name) == getattr(target.settings, name) and key in target.settings.origin.sources:
                        sources[key] = target.settings.origin.sources[key]
                origin = replace(settings.origin, sources=MappingProxyType(sources))
                settings = replace(settings, origin=origin)
                if settings == previous.settings:
                    # A new immutable publication shares the same generation's leases and resources.
                    with self._lock:
                        if self._polling and not self._closed:
                            old.value = replace(old.value, revision=target.revision, effective_sources=origin.sources)
                else:
                    catalog = configured_line_catalog(settings)
                    candidate = previous.database_sources.fork_snapshot(settings.database_sources_json, source_bindings(settings, catalog))
                    validate_sources(settings, catalog, candidate)
                    services = self._build(previous, settings, catalog, candidate)
                    if services.database_sources is not candidate or services.settings != settings:
                        raise ValueError('候选服务图配置不一致')
                    generation = _Generation(ConfigurationPublication(services, settings, target.revision, origin.sources))
                    with self._lock:
                        if old.value.services is not previous:
                            raise RuntimeError('服务图已变化，下次重新装配')
                        if self._polling and not self._closed:
                            candidate.capacity.register_sources(candidate.configs())
                            self._current = generation
                            self._status = replace(self._status, hot_revision=target.revision, hot_loaded_at=datetime.now(timezone.utc).isoformat())
                            old.retired = True
                            candidate = None
            with self._lock:
                self._status = replace(self._status, error=None)
        except (PostgresError, OSError, RuntimeError, ValueError, TypeError):
            with self._lock:
                self._status = replace(self._status, error='业务配置暂无法加载，保留上次运行快照')
        finally:
            try:
                if candidate is not None:
                    candidate.close()
                self._release(old)
            finally:
                with self._lock:
                    self._busy = False
        with self._lock:
            return self._current.value.revision
