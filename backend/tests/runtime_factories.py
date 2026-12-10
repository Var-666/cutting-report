"""Build typed runtime shapes with explicit test dependencies."""
from dataclasses import dataclass, fields, replace
from contextlib import nullcontext
from typing import NoReturn

from fastapi import FastAPI

from app.runtime.configuration_runtime import ConfigurationPublication
from app.runtime.application import ApplicationRuntime
from app.runtime.database import DatabaseServices
from app.modules.cutting.runtime import DeviceRuntime


class _MissingDependency:
    def __init__(self, field: str) -> None:
        self.field = field

    def _fail(self, *_args, **_kwargs) -> NoReturn:
        raise AssertionError(f"测试未提供 {self.field}")

    __getattr__ = _fail
    __call__ = _fail
    __bool__ = _fail
    __getitem__ = _fail
    __iter__ = _fail
    __len__ = _fail


def _missing_fields(runtime_type) -> dict:
    return {field.name: _MissingDependency(field.name) for field in fields(runtime_type)}


_APPLICATION = ApplicationRuntime(**_missing_fields(ApplicationRuntime))
_DATABASE = DatabaseServices(**_missing_fields(DatabaseServices))
_DEVICE = DeviceRuntime(**_missing_fields(DeviceRuntime))


@dataclass
class FixedLease:
    runtime: 'FixedPublications'
    publication: ConfigurationPublication

    def release(self):
        pass  # Explicit unit-test graphs have no pool to retire.


class FixedPublications:
    """Only for manually assembled unit graphs, never a database-backed startup."""
    def __init__(self, runtime):
        self.runtime = runtime

    def poll(self):
        return 1

    def reserve(self, parent=None):
        if parent is not None:
            return FixedLease(self, parent.publication)
        services = self.runtime.database_runtime.snapshot()
        automation = self.runtime.automation_runtime
        settings = services.settings if isinstance(automation, _MissingDependency) else automation.snapshot()[0]
        return FixedLease(self, ConfigurationPublication(services, settings, 1))

    def bind(self, lease):
        return nullcontext(lease.publication)

    def operation(self, *, fresh=False):
        return self.bind(self.reserve())

    def inspect(self):
        return self.reserve().publication, None


def make_application_runtime(**overrides) -> ApplicationRuntime:
    result = replace(_APPLICATION, **overrides)
    if 'configuration_runtime' not in overrides:
        result.configuration_runtime = FixedPublications(result)
    return result


def make_database_services(**overrides) -> DatabaseServices:
    return replace(_DATABASE, **overrides)


def make_device_runtime(**overrides) -> DeviceRuntime:
    return replace(_DEVICE, **overrides)


def install_runtime(app: FastAPI, application_runtime: ApplicationRuntime) -> None:
    app.state.runtime = application_runtime


def make_pipeline_stub(**services):
    from types import SimpleNamespace

    known = ("query_service", "range_service", "energy_service", "energy_period_service")
    return SimpleNamespace(**({name: _MissingDependency(f"pipeline.{name}") for name in known} | services))
