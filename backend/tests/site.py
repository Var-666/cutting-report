"""One disposable state database per site, shared by HTTP and browser scenarios."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql

from app.config import Settings
from app.database.business_configuration import BusinessConfigurationRepository
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import apply_migrations
from app.database.source_registry import source_configs_json
from app.database.users import UserRepository
from app.deployment_configuration import DeploymentConfiguration, read_deployment
from app.models.business_configuration import BusinessConfiguration
from app.models.database_sources import DatabaseSourceConfig

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "local-only-operator"
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass
class Site:
    db: PostgresDatabase
    deployment: DeploymentConfiguration
    settings: Settings

    def account(self, name: str, role: str = "worker") -> dict:
        return UserRepository(self.db).create_user(
            username=name,
            display_name=name,
            role=role,
            password=PASSWORD,
            now=datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        )


def database_port(key: str) -> int:
    if not os.getenv(key):
        raise RuntimeError(f"{key} is required. Start the isolated databases with scripts/test_local.sh")
    return int(os.environ[key])


def configuration(root: Path, welding: DatabaseSourceConfig | None = None) -> Settings:
    catalog = json.loads((ROOT / "backend/app/configuration/production_lines.example.json").read_text())
    for line in catalog["lines"]:
        if line["type"] == "welding":
            line["enabled"] = welding is not None
    sources = [
        DatabaseSourceConfig(
            id="cutting-production",
            name="切割",
            engine="sqlserver",
            host="cutting.invalid",
            port=1433,
            database="demo",
            username="reader",
            enabled=False,
        ),
        welding
        or DatabaseSourceConfig(
            id="welding-production",
            name="焊接",
            engine="mysql",
            host="welding.invalid",
            port=3306,
            database="demo",
            username="reader",
            enabled=False,
        ),
    ]
    return Settings(
        project_root=root,
        app_env="test",
        data_source_mode="demo",
        production_lines_json=json.dumps(catalog),
        database_sources_json=source_configs_json(sources),
        auth_cookie_secure=False,
        alarm_monitor_enabled=False,
        sso_enabled=False,
        worker_database_auth_enabled=False,
        file_database_enabled=False,
        magic_box_enabled=False,
        smtp_enabled=False,
        llm_enabled=False,
        energy_api_enabled=False,
    )


@contextmanager
def isolated_site(
    root: Path, welding: DatabaseSourceConfig | None = None, *, model_port: int | None = None,
    pdm: DatabaseSourceConfig | None = None, profile: DatabaseSourceConfig | None = None,
) -> Iterator[Site]:
    name = "site_" + uuid4().hex
    port = database_port("TEST_POSTGRES_PORT")
    deployment = read_deployment(
        root,
        {
            "APP_ENV": "test",
            "AUTH_COOKIE_SECURE": "false",
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": str(port),
            "POSTGRES_DATABASE": name,
            "POSTGRES_USER": "cutting_app",
            "POSTGRES_PASSWORD": "p5-app-test-only",
        },
    )
    settings = replace(
        configuration(root, welding),
        postgres_host="127.0.0.1",
        postgres_port=port,
        postgres_database=name,
        postgres_user="cutting_app",
        postgres_password="p5-app-test-only",
    )
    if profile is not None:
        settings = replace(settings, database_sources_json=json.dumps(
            json.loads(settings.database_sources_json) + json.loads(source_configs_json([profile]))))
    if pdm is not None:
        sources = json.loads(settings.database_sources_json)
        sources.extend(json.loads(source_configs_json([pdm])))
        settings = replace(settings, file_database_enabled=True, file_source_key=pdm.id,
                           database_sources_json=json.dumps(sources))
    if model_port is not None:
        settings = replace(
            settings,
            llm_enabled=True,
            llm_base_url=f"http://127.0.0.1:{model_port}",
            llm_api_key="test-only",
            llm_model="browser-fixture",
        )
    settings.ensure_runtime_dirs()
    with temporary_database(name, port):
        owner = replace(
            settings, postgres_user="cutting_migrator", postgres_password="p5-migrator-test-only"
        )
        with PostgresDatabase(owner) as maintenance:
            with maintenance.connect() as connection:
                apply_migrations(connection)
                grants = (ROOT / "scripts/postgres/grant_runtime.sql").read_text()
                connection.execute(grants.replace("BEGIN;", "").replace("COMMIT;", ""), prepare=False)
            repo = BusinessConfigurationRepository(maintenance, deployment=deployment)
            config = BusinessConfiguration.from_settings(settings)
            pending = repo.initialize(config, initialized_by="install", updated_by="isolated-site")
            repo.mark_verified(expected_configuration=config, expected_revision=pending.revision)
        with PostgresDatabase(deployment) as db:
            db.check_runtime()
            yield Site(db, deployment, settings)


@contextmanager
def temporary_database(name: str, port: int) -> Iterator[None]:
    with psycopg.connect(
        host="127.0.0.1",
        port=port,
        dbname="p5_test",
        user="postgres",
        autocommit=True,
        password=os.getenv("TEST_POSTGRES_PASSWORD", "p5-isolated-test-only"),
        connect_timeout=5,
    ) as admin:
        ident = sql.Identifier(name)
        admin.execute(sql.SQL("CREATE DATABASE {} OWNER cutting_migrator").format(ident))
        try:
            yield
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(ident))
