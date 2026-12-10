"""Deployment-only inputs for explicitly assembling a verified PostgreSQL snapshot."""
from __future__ import annotations

from collections import ChainMap
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv.parser import parse_stream
from dotenv.variables import Variable, parse_variables

from app.config import ConfigurationOrigin, Settings
from app.configuration_loader import DEPENDENCY_ENVIRONMENT, ENV_FIELDS, configuration_value


@dataclass(frozen=True, slots=True, repr=False)
class DeploymentConfiguration:
    project_root: Path
    app_env: str
    timezone: str
    app_version: str
    cors_origins: tuple[str, ...]
    auth_cookie_secure: bool
    postgres_host: str
    postgres_port: int
    postgres_database: str
    postgres_user: str
    postgres_password: str
    external_environment: Mapping[str, str] = field(repr=False)
    sources: Mapping[str, str] = field(repr=False)

    # Code-owned pool limits, not additional deployment inputs.
    postgres_pool_min_size: ClassVar[int] = Settings.__dataclass_fields__['postgres_pool_min_size'].default
    postgres_pool_max_size: ClassVar[int] = Settings.__dataclass_fields__['postgres_pool_max_size'].default
    postgres_connect_timeout_seconds: ClassVar[int] = Settings.__dataclass_fields__['postgres_connect_timeout_seconds'].default

    def assemble(self, business: dict[str, Any], business_sources: Mapping[str, str]) -> Settings:
        deployment = {name: getattr(self, name) for name in DEPLOYMENT_FIELDS}
        origin = ConfigurationOrigin(MappingProxyType({}), MappingProxyType({**self.sources, **business_sources}))
        return Settings(project_root=self.project_root, origin=origin, **deployment, **business)


DEPLOYMENT_FIELDS = {item.name: ENV_FIELDS[item.name] for item in fields(DeploymentConfiguration)
                     if item.name in ENV_FIELDS}
_DEPLOY_KEYS = frozenset(item.metadata['env'] for item in DEPLOYMENT_FIELDS.values())
_BLOCKED = frozenset(item.metadata['env'] for item in ENV_FIELDS.values()) - _DEPLOY_KEYS


def _root_values(root: Path, process: Mapping[str, str]) -> dict[str, str]:
    if process.get('PYTHON_DOTENV_DISABLED', '').casefold() in {'1', 'true', 't', 'yes', 'y'}:
        return {}
    values: dict[str, str | None] = {}
    forbidden = set(_BLOCKED)
    process_values: dict[str, str | None] = {key: process[key] for key in process if key not in _BLOCKED}
    scope = ChainMap(process_values, values)
    try:
        with (root / '.env').open(encoding='utf-8') as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    raise ValueError(f'.env 第 {binding.original.line} 行格式无效')
                key = binding.key
                if key is None or key in _BLOCKED or key in process:
                    continue
                atoms = tuple(parse_variables(binding.value or ''))
                if any(isinstance(atom, Variable) and atom.name in forbidden for atom in atoms):
                    forbidden.add(key)
                    values.pop(key, None)
                else:
                    forbidden.discard(key)
                    values[key] = ''.join(atom.resolve(scope) for atom in atoms) if binding.value is not None else None
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError):
        raise ValueError('无法读取项目根部署配置') from None
    allowed = _DEPLOY_KEYS | DEPENDENCY_ENVIRONMENT
    if forbidden & allowed:
        raise ValueError('部署或外部依赖配置不能引用旧业务环境字段')
    return {key: value for key, value in values.items() if key in allowed and value is not None}


def read_deployment(root: Path, process: Mapping[str, str]) -> DeploymentConfiguration:
    """Pure input boundary: explicit native process overrides the project root file."""
    base = _root_values(root, process)
    allowed = _DEPLOY_KEYS | DEPENDENCY_ENVIRONMENT
    values = {**base, **{key: process[key] for key in allowed if key in process}}
    parsed: dict[str, Any] = {}
    sources = {}
    for name, item in DEPLOYMENT_FIELDS.items():
        key = item.metadata['env']
        try:
            parsed[name] = configuration_value(item, values)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f'{key} 部署值无效') from None
        sources[key] = 'process' if key in process else '.env' if key in base else 'default'
    if not 1 <= parsed['postgres_port'] <= 65535:
        raise ValueError('POSTGRES_PORT 必须在 1 到 65535 之间')
    try:
        ZoneInfo(parsed['timezone'])
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('APP_TIMEZONE 无效') from None
    external = {key: values[key] for key in DEPENDENCY_ENVIRONMENT if key in values}
    return DeploymentConfiguration(project_root=root, **parsed, external_environment=MappingProxyType(external),
                                   sources=MappingProxyType(sources))
