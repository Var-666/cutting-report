"""Process boot and operation-bound views; this module performs no I/O on import."""
import os
from pathlib import Path
from typing import Protocol

from app.config import Settings
from app.database.postgres import PostgresDatabase
from app.deployment_configuration import DeploymentConfiguration, read_deployment
from app.runtime.configuration_runtime import ConfigurationRuntime
from app.runtime.database import DatabaseServices


def process_deployment() -> DeploymentConfiguration:
    deployment = read_deployment(Path(__file__).resolve().parents[3], os.environ)
    os.environ.update(deployment.external_environment)
    return deployment


class AutomationSnapshots(Protocol):
    def snapshot(self) -> tuple[Settings, int]: ...


class DatabaseSnapshots(Protocol):
    def snapshot(self) -> DatabaseServices: ...


class PublishedAutomation:
    def __init__(self, runtime: ConfigurationRuntime) -> None:
        self.runtime = runtime

    def snapshot(self) -> tuple[Settings, int]:
        lease = self.runtime.bound()
        if not lease:
            raise RuntimeError('自动化配置读取缺少操作租约')
        return lease.publication.automation_settings, lease.publication.revision


class PublishedDatabase:
    def __init__(self, runtime: ConfigurationRuntime) -> None:
        self.runtime = runtime

    @property
    def current_context(self) -> DatabaseServices:
        return self.runtime.inspect()[0].services

    def snapshot(self) -> DatabaseServices:
        lease = self.runtime.bound()
        if not lease:
            raise RuntimeError('业务服务读取缺少操作租约')
        return lease.publication.services

    def activate_pdm_catalog(self, database: PostgresDatabase) -> None:
        self.runtime.activate_pdm_catalog()
