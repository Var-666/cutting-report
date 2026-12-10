"""Immutable source snapshots with lazy, reusable engine-specific clients."""
from __future__ import annotations

import json
import hashlib
from threading import RLock
from types import MappingProxyType
from typing import Mapping, Sequence

from app.models.database_sources import SOURCE_CONFIGS, DatabaseSourceConfig, DatabaseSourceView
from app.database.sqlserver import SqlServerClient
from app.database.mysql import MySqlClient
from app.core.sql_capacity import SqlCapacity

RESERVED_SOURCES = {'production', 'worker', 'file', 'welding', 'sqlite'}


class SourceNotFound(ValueError):
    pass


class SourceConflict(ValueError):
    pass


class _SharedClient:
    """A lazy client shared only by isolated snapshot registries with the same fingerprint."""
    def __init__(self, client: SqlServerClient | MySqlClient | None = None) -> None:
        self.client = client
        self.owners = 1
        self.lock = RLock()

    def release(self) -> None:
        with self.lock:
            self.owners -= 1
            if self.owners == 0 and isinstance(self.client, MySqlClient):
                self.client.close()


class DatabaseSourceRegistry:
    def __init__(self, configs: Sequence[DatabaseSourceConfig] = (), *,
                 bindings: Mapping[str, tuple[str, ...]] | None = None, capacity: SqlCapacity | None = None, register: bool = True) -> None:
        sources = {config.id: config for config in configs}
        if len(sources) != len(configs) or sources.keys() & RESERVED_SOURCES:
            raise ValueError('数据源 ID 重复或使用了系统保留名称')
        if any(config.enabled and not config.password.get_secret_value() for config in configs):
            raise ValueError('启用的数据源必须配置密码')
        self._sources = MappingProxyType(sources)
        self._capacity = capacity
        if register and capacity is not None:
            capacity.register_sources(configs)
        # Declared consumers can be deployed before their optional source is registered.
        self._bindings = MappingProxyType({key: refs for key, refs in (bindings or {}).items() if key in sources})
        self._clients: dict[str, SqlServerClient | MySqlClient] = {}
        self._shared: dict[str, _SharedClient] | None = None
        self._closed_snapshot = False
        self._lock = RLock()

    @property
    def capacity(self) -> SqlCapacity:
        if self._capacity is None:
            raise RuntimeError("数据源目录未装配 SQL 容量")
        return self._capacity

    @classmethod
    def from_json(cls, value: str, *, previous: DatabaseSourceRegistry | None = None,
                  bindings: Mapping[str, tuple[str, ...]] | None = None, capacity: SqlCapacity | None = None) -> DatabaseSourceRegistry:
        registry = cls(SOURCE_CONFIGS.validate_json(value), bindings=bindings, capacity=previous._capacity if previous else capacity,
                       register=previous is None)
        if previous is not None:
            with previous._lock:
                registry._clients = {key: client for key, client in previous._clients.items()
                    if key in registry._sources and registry.fingerprint(key) == previous.fingerprint(key)}
        return registry

    def fork_snapshot(self, value: str, bindings: Mapping[str, tuple[str, ...]]) -> DatabaseSourceRegistry:
        """Share lazy slots, even when neither graph has opened that source yet."""
        child = DatabaseSourceRegistry(SOURCE_CONFIGS.validate_json(value), bindings=bindings,
                                       capacity=self._capacity, register=False)
        with self._lock:
            if self._closed_snapshot:
                raise RuntimeError('数据源快照已关闭')
            if self._shared is None:
                self._shared = {key: _SharedClient(self._clients.get(key)) for key in self._sources}
            child._shared = {}
            for key in child._sources:
                if key in self._shared and self.fingerprint(key) == child.fingerprint(key):
                    slot = self._shared[key]
                    with slot.lock:
                        slot.owners += 1
                    child._shared[key] = slot
                else:
                    child._shared[key] = _SharedClient()
        return child

    def get(self, source_id: str) -> DatabaseSourceConfig:
        try:
            return self._sources[source_id]
        except KeyError:
            raise SourceNotFound('数据源不存在') from None

    def client(self, source_id: str) -> SqlServerClient | MySqlClient:
        config = self.get(source_id)
        with self._lock:
            if self._closed_snapshot:
                raise RuntimeError('数据源快照已关闭')
            if self._shared is not None:
                slot = self._shared[source_id]
                with slot.lock:
                    if slot.client is None:
                        slot.client = self._new_client(config)
                    return slot.client
            if source_id not in self._clients:
                self._clients[source_id] = self._new_client(config)
            return self._clients[source_id]

    def _new_client(self, config: DatabaseSourceConfig) -> SqlServerClient | MySqlClient:
        return SqlServerClient(config, capacity=self.capacity) if config.engine == 'sqlserver' else MySqlClient(config, capacity=self.capacity)

    def fingerprint(self, source_id: str) -> str:
        config = self.get(source_id)
        # Quotas do not change data identity or invalidate P1 snapshots/analysis history.
        value = [{**config.model_dump(mode='json', exclude={'password', 'sql_max_concurrent'}),
                  'password': config.password.get_secret_value()}]
        return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()

    def connection_identity(self, source_id: str) -> str:
        config = self.get(source_id)
        value = config.model_dump(include={'id', 'engine', 'host', 'port', 'database', 'username'})
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def validate_lines(self, catalog, *, demo: bool = False) -> None:
        for line in catalog.lines:
            config = self.get(line.source_key)
            engine = "mysql" if line.type == "welding" else "sqlserver"
            if config.engine != engine:
                raise SourceConflict("产线类型与数据源引擎不兼容")
            if line.enabled and not config.enabled and not (demo and line.type == "cutting"):
                raise SourceConflict("启用的产线不能绑定停用的数据源")

    def view(self, source_id: str) -> DatabaseSourceView:
        config = self.get(source_id)
        configured = bool(config.password.get_secret_value())
        return DatabaseSourceView(**config.model_dump(exclude={'password'}),
            password_configured=configured, configured=bool(config.host and config.database and config.username and configured),
            references=list(self._bindings.get(source_id, ())))

    def list(self) -> list[DatabaseSourceView]:
        return [self.view(key) for key in sorted(self._sources)]

    def configs(self) -> list[DatabaseSourceConfig]:
        return list(self._sources.values())

    def require_unbound(self, source_id: str) -> None:
        self.get(source_id)
        if self._bindings.get(source_id):
            raise SourceConflict('数据源已被业务模块引用，不能删除或更换数据库类型')

    def close(self) -> None:
        with self._lock:
            if self._shared is not None:
                if not self._closed_snapshot:
                    self._closed_snapshot = True
                    for slot in self._shared.values():
                        slot.release()
                return
            for client in self._clients.values():
                if isinstance(client, MySqlClient):
                    client.close()


def source_configs_json(configs: list[DatabaseSourceConfig]) -> str:
    # SecretStr serialization is redacted by default; plaintext exists only in the protected env file.
    return json.dumps([{**config.model_dump(mode='json', exclude={'password'}),
        'password': config.password.get_secret_value()} for config in configs], ensure_ascii=False)
