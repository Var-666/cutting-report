"""Side-effect-free environment parsing, shared by startup and diagnostics."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from dotenv.parser import parse_stream
from dotenv.variables import parse_variables
from pydantic import ValidationError

from app.config import DEFAULT_ENERGY_API_URL
from app.models.database_sources import SOURCE_CONFIGS


PAGE_OWNED_SWITCHES = frozenset({'WORKER_DATABASE_AUTH_ENABLED', 'FILE_DATABASE_ENABLED', 'LLM_ENABLED', 'SMTP_ENABLED'})
EXTERNAL_SWITCHES = PAGE_OWNED_SWITCHES | {'ENERGY_API_ENABLED', 'MAGIC_BOX_ENABLED', 'SSO_ENABLED'}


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


def read_env_file(path: Path, *, environment: Mapping[str, str], interpolate: bool) -> tuple[dict[str, str | None], list[str]]:
    values: dict[str, str | None] = {}
    errors = []
    try:
        with path.open(encoding="utf-8") as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    errors.append(f"第 {binding.original.line} 行格式无效")
                elif binding.key is not None:
                    value = binding.value
                    if interpolate and value is not None:
                        scope = {**values, **environment}
                        value = "".join(atom.resolve(scope) for atom in parse_variables(value))
                    values[binding.key] = value
    except FileNotFoundError:
        return values, errors
    except (OSError, UnicodeError):
        errors.append("文件无法读取")
    return values, errors


def load_environment(root: Path, process: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str], list[str]]:
    disabled = {"1", "true", "t", "yes", "y"}
    if process.get("PYTHON_DOTENV_DISABLED", "").casefold() in disabled:
        return dict(process), dict.fromkeys(process, "process"), []
    base, base_errors = read_env_file(root / ".env", environment=process, interpolate=True)
    base_process = {**{key: value for key, value in base.items() if value is not None}, **process}
    if base_process.get("PYTHON_DOTENV_DISABLED", "").casefold() in disabled:
        runtime, runtime_errors = {}, []
    else:
        runtime, runtime_errors = read_env_file(root / "data/settings.env", environment={}, interpolate=False)
    values = {key: value for key, value in base.items() if value is not None}
    sources = dict.fromkeys(values, ".env")
    values.update(process)
    sources.update(dict.fromkeys(process, "process"))
    for key, value in runtime.items():
        if value is not None:
            values[key], sources[key] = value, "data/settings.env"
    errors = [f".env：{message}" for message in base_errors]
    errors.extend(f"data/settings.env：{message}" for message in runtime_errors)
    return values, sources, errors
