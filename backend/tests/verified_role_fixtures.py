"""Explicit preparation of isolated process fixtures. Never seed via production startup."""
from dataclasses import replace
import re

from app.config import Settings
from app.database.business_configuration import BusinessConfigurationRepository, ConfigurationNotInitialized
from app.database.postgres import PostgresDatabase
from app.deployment_configuration import DEPLOYMENT_FIELDS, DeploymentConfiguration, read_deployment
from app.models.business_configuration import BusinessConfiguration, SWITCH_KEYS
from tests.database_test_config import database_test_port


def deployment_for_fixture(cfg: Settings) -> DeploymentConfiguration:
    values = {'PYTHON_DOTENV_DISABLED': 'true'}
    for name, field in DEPLOYMENT_FIELDS.items():
        value = getattr(cfg, name)
        values[field.metadata['env']] = ','.join(value) if isinstance(value, tuple) else str(value)
    return read_deployment(cfg.project_root, values)


def verified_deployment(cfg: Settings) -> DeploymentConfiguration:
    """Seed exactly once, under the test migrator, after final fixture customization."""
    if not (cfg.postgres_host == '127.0.0.1' and cfg.postgres_port == database_test_port('TEST_POSTGRES_PORT')
            and cfg.postgres_user == 'cutting_app' and re.fullmatch(r'cutting_test_[0-9a-f]{32}', cfg.postgres_database)):
        raise ValueError('only a randomly provisioned isolated test DB may be seeded')
    deployment = deployment_for_fixture(cfg)
    maint = replace(cfg, postgres_user='cutting_migrator', postgres_password='p5-migrator-test-only')
    with PostgresDatabase(maint) as db:
        repo = BusinessConfigurationRepository(db, deployment=deployment)
        try:
            repo.read()
        except ConfigurationNotInitialized:
            # Settings here are the explicit test inputs, not a captured production process.
            origin = replace(cfg.origin, sources={**cfg.origin.sources, **dict.fromkeys(SWITCH_KEYS.values(), 'data/settings.env')})
            candidate = BusinessConfiguration.from_settings(replace(cfg, origin=origin))
            pending = repo.initialize(candidate, initialized_by='install', updated_by='test-fixture')
            repo.mark_verified(expected_configuration=candidate, expected_revision=pending.revision)
    return deployment


def build_domain_runtime(cfg: Settings, *, role):
    """Independent domain observations may advance five seconds without a real sleep."""
    from itertools import count
    from app.runtime.application import build_runtime
    return build_runtime(verified_deployment(cfg), role=role, clock=count(0, 6).__next__)


def current_services(runtime):
    with runtime.configuration_runtime.operation() as publication:
        return publication.services
