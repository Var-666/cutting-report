"""Explicit configuration loading for application and maintenance entry points."""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import Field, fields, replace
from pathlib import Path

from app.config import DEPRECATED_ENV_KEYS, ConfigurationOrigin, Settings
from app.configuration_sources import EXTERNAL_SWITCHES, PAGE_OWNED_SWITCHES, load_environment, resolve_external_settings


ENV_FIELDS = {item.name: item for item in fields(Settings) if 'env' in item.metadata}

# Libraries resolve these settings from the process, including when starting their own subprocesses.
DEPENDENCY_ENVIRONMENT = frozenset({
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
    'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy', 'REQUEST_METHOD',
    'SSL_CERT_FILE', 'SSL_CERT_DIR',
    'ODBCINI', 'ODBCSYSINI', 'ODBCINSTINI', 'ODBCSEARCH', 'ODBCINSTUI',
    'OPENSSL_CONF', 'OPENSSL_MODULES', 'KRB5_CONFIG', 'KRB5CCNAME', 'KRB5_KTNAME',
    'PGSSLMODE', 'PGSSLROOTCERT', 'PGSSLCERT', 'PGSSLKEY', 'PGSSLCRL', 'PGSSLCRLDIR',
    'PGSSLPASSWORD', 'PGSSLMINPROTOCOLVERSION', 'PGSSLMAXPROTOCOLVERSION',
    'PGCHANNELBINDING', 'PGGSSENCMODE', 'PGKRBSRVNAME', 'PGGSSLIB',
    'PGSERVICE', 'PGSERVICEFILE', 'PGSYSCONFDIR', 'PGPASSFILE',
    'PGTARGETSESSIONATTRS', 'PGHOSTADDR', 'PGREQUIREAUTH', 'PGSSLNEGOTIATION',
    'PGAPPNAME', 'PGCLIENTENCODING', 'PGREQUIREPEER', 'PGSSLCERTMODE',
    'PGSSLSNI', 'PGSSLCOMPRESSION', 'PGGSSDELEGATION', 'PGLOADBALANCEHOSTS',
    'PGMINPROTOCOLVERSION', 'PGMAXPROTOCOLVERSION',
    'PLAYWRIGHT_BROWSERS_PATH', 'PLAYWRIGHT_NODEJS_PATH', 'PLAYWRIGHT_HOST_PLATFORM_OVERRIDE',
    'NODE_EXTRA_CA_CERTS', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_RUNTIME_DIR',
    'PATH', 'PYTHONPATH', 'HOME', 'TMPDIR', 'TMP', 'TEMP', 'TZ',
})


def configuration_value(item: Field, values: Mapping[str, str]) -> object:
    value = values.get(item.metadata['env'])
    parse = item.metadata['parse']
    if value is None or value == '' and parse in (int, float):
        return item.default
    return parse(value) if parse is not None else value


def _load_settings(root: Path, process: Mapping[str, str], *, postgres_only: bool) -> tuple[Settings, dict[str, str]]:
    values, sources, _ = load_environment(root, process)
    if not postgres_only:
        values, sources = resolve_external_settings(values, sources)
    origin = ConfigurationOrigin(dict(process), sources, frozenset(key for key, value in values.items() if value == ''))
    settings = replace(
        Settings(project_root=root, origin=origin),
        **{name: configuration_value(item, values) for name, item in ENV_FIELDS.items()
           if not postgres_only or name.startswith('postgres_')},
    )
    return settings, values


def load_settings(root: Path, process: Mapping[str, str]) -> Settings:
    """Read the supplied deployment without mutating either environment."""
    return _load_settings(root, process, postgres_only=False)[0]


def load_process_settings(*, postgres_only: bool = False) -> Settings:
    """Load one startup snapshot and supply only external library environment keys."""
    settings, values = _load_settings(Path(__file__).resolve().parents[2], dict(os.environ), postgres_only=postgres_only)
    os.environ.update({key: values[key] for key in DEPENDENCY_ENVIRONMENT & values.keys()})
    return settings


def warn_deprecated_environment(process: Mapping[str, str]) -> None:
    values, sources, _ = load_environment(Path(__file__).resolve().parents[2], process)
    keys = DEPRECATED_ENV_KEYS.intersection(values)
    keys |= {key for key in EXTERNAL_SWITCHES.intersection(values)
             if key not in PAGE_OWNED_SWITCHES or sources.get(key) != 'data/settings.env'}
    if keys:
        logging.getLogger('app.config').warning('以下环境变量已废弃并忽略：%s', ', '.join(sorted(keys)))
