"""Shared P4-B setup: real verified 017 and a local deployment that has no usable legacy configuration."""
import builtins
import io
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.database.business_configuration import BusinessConfigurationRepository
from app.database.postgres import PostgresDatabase
from app.deployment_configuration import DeploymentConfiguration, read_deployment
from app.models.business_configuration import BusinessConfiguration
from app.runtime.configuration import VerifiedConfigurationSnapshot, read_verified_snapshot
from tests.line_fixtures import configuration


@dataclass(frozen=True)
class PublicationState:
    database: PostgresDatabase
    owner: PostgresDatabase
    deployment: DeploymentConfiguration
    initial: VerifiedConfigurationSnapshot


@pytest.fixture
def publication_state(postgres_state, tmp_path):
    db, cfg, maintenance = postgres_state
    deployment = read_deployment(tmp_path, {
        'APP_ENV': 'production', 'POSTGRES_HOST': cfg.postgres_host, 'POSTGRES_PORT': str(cfg.postgres_port),
        'POSTGRES_DATABASE': cfg.postgres_database, 'POSTGRES_USER': cfg.postgres_user,
        'POSTGRES_PASSWORD': cfg.postgres_password,
    })
    old = configuration(tmp_path, real=True, welding=True, report_data_cache_seconds=89, llm_enabled=True,
                        llm_base_url='https://fixture-provider.invalid/v1', llm_api_key='fixture-provider-secret',
                        llm_model='model-one', smtp_password='fixture-mail-secret')
    with PostgresDatabase(maintenance) as owner:
        repo = BusinessConfigurationRepository(owner, deployment=deployment)
        candidate = BusinessConfiguration.from_settings(old)
        pending = repo.initialize(candidate, initialized_by='legacy_import', updated_by='fixture')
        repo.mark_verified(expected_revision=pending.revision, expected_configuration=candidate)
        initial = read_verified_snapshot(db, deployment)
        yield PublicationState(db, owner, deployment, initial)


@contextmanager
def forbid_legacy_configuration_io(root: Path, monkeypatch):
    paths = {str(root/'.env'), str(root/'data/settings.env'), str(root/'data/settings.env.lock')}
    attempted = []
    def protect(opener):
        def guarded(file, *args, **kwargs):
            if isinstance(file, (str, bytes, os.PathLike)) and os.path.abspath(os.fsdecode(file)) in paths:
                attempted.append(os.fsdecode(file))
                raise AssertionError('unexpected legacy configuration I/O')
            return opener(file, *args, **kwargs)
        return guarded

    with monkeypatch.context() as scoped:
        for module in (builtins, io, os):
            scoped.setattr(module, 'open', protect(module.open))
        yield
    assert not attempted
