"""Ordinary maintenance commands pin one verified configuration, without starting a role."""
from collections.abc import Iterator
from contextlib import contextmanager

from app.database.postgres import PostgresDatabase
from app.deployment_configuration import DeploymentConfiguration
from app.runtime.configuration import VerifiedConfigurationSnapshot, read_verified_snapshot
from app.runtime.configuration_operations import process_deployment


@contextmanager
def verified_command(deployment: DeploymentConfiguration | None = None
                     ) -> Iterator[tuple[PostgresDatabase, VerifiedConfigurationSnapshot]]:
    deployment = deployment or process_deployment()
    if deployment.postgres_user != 'cutting_app':
        raise ValueError('读取业务配置必须使用普通运行角色')
    with PostgresDatabase(deployment) as database:
        snapshot = read_verified_snapshot(database, deployment)
        # The snapshot transaction is closed before caller-specific or external work.
        yield database, snapshot
