"""Read legacy environment files for migration and diagnostics only."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from dotenv.parser import parse_stream
from dotenv.variables import parse_variables

from app.config import ENV_FIELDS, ConfigurationOrigin, Settings, configuration_value
from app.configuration.external import resolve_external_settings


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
    values = {key: value for key, value in base.items() if value is not None}
    sources = dict.fromkeys(values, ".env")
    values.update(process)
    sources.update(dict.fromkeys(process, "process"))
    if values.get("PYTHON_DOTENV_DISABLED", "").casefold() in disabled:
        runtime, runtime_errors = {}, []
    else:
        runtime, runtime_errors = read_env_file(root / "data/settings.env", environment={}, interpolate=False)
    for key, value in runtime.items():
        if value is not None:
            values[key], sources[key] = value, "data/settings.env"
    errors = [f".env：{message}" for message in base_errors]
    errors.extend(f"data/settings.env：{message}" for message in runtime_errors)
    return values, sources, errors


def load_settings(root: Path, process: Mapping[str, str], *,
                  address_defaults: Mapping[str, str] | None = None) -> Settings:
    """Replay legacy settings from the supplied deployment without modifying its environment."""
    values, sources, _ = load_environment(root, process)
    # Missing legacy fields inherit the verified old release's defaults. Explicit blanks stay blank.
    if address_defaults:
        values = {**address_defaults, **values}
    values, sources = resolve_external_settings(values, sources)
    origin = ConfigurationOrigin(dict(process), sources, frozenset(key for key, value in values.items() if value == ''))
    return replace(
        Settings(project_root=root, origin=origin),
        **{name: configuration_value(item, values) for name, item in ENV_FIELDS.items()},
    )
