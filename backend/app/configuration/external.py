"""Derive external service switches from configured connections and credentials."""
from __future__ import annotations

from pydantic import ValidationError

from app.config import DEFAULT_ENERGY_API_URL
from app.models.database_sources import SOURCE_CONFIGS


PAGE_OWNED_SWITCHES = frozenset({'WORKER_DATABASE_AUTH_ENABLED', 'FILE_DATABASE_ENABLED', 'LLM_ENABLED', 'SMTP_ENABLED'})


def configured_sql_sources(value: str) -> set[str]:
    try:
        items = SOURCE_CONFIGS.validate_json(value)
    except ValidationError:
        return set()
    return {item.id for item in items if item.engine == 'sqlserver' and item.enabled and item.password.get_secret_value()}


def resolve_external_settings(values: dict[str, str], sources: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    def filled(*keys: str) -> bool:
        return all(values.get(key, '').strip() for key in keys)

    connected = configured_sql_sources(values.get('DATABASE_SOURCES_JSON', '[]'))
    derived = {
        'ENERGY_API_ENABLED': bool(values.get('ENERGY_API_BASE_URL', DEFAULT_ENERGY_API_URL).strip())
        and filled('ENERGY_API_USERNAME', 'ENERGY_API_PASSWORD'),
        'SSO_ENABLED': filled('SSO_ISSUER', 'SSO_CLIENT_ID', 'SSO_CLIENT_SECRET', 'SSO_REDIRECT_URI'),
        'LLM_ENABLED': filled('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL'),
        'SMTP_ENABLED': filled('SMTP_HOST', 'SMTP_FROM_EMAIL'),
        'WORKER_DATABASE_AUTH_ENABLED': values.get('WORKER_SOURCE_KEY') in connected,
        'FILE_DATABASE_ENABLED': values.get('FILE_SOURCE_KEY') in connected,
        'MAGIC_BOX_ENABLED': values.get('DISPATCH_SOURCE_KEY') in connected,
    }
    resolved = dict(values)
    resolved_sources = dict(sources)
    for key, enabled in derived.items():
        if key in PAGE_OWNED_SWITCHES and sources.get(key) == 'data/settings.env':
            continue
        resolved[key] = str(enabled).lower()
        resolved_sources[key] = 'derived' if enabled else 'default'
    return resolved, resolved_sources
