"""Run the maintenance entry point against disposable historical PostgreSQL schemas."""
import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import DIRECTORY, VERSIONS, validate_predecessor_schema
from app.deployment_configuration import read_deployment
from tests.site import ROOT, configuration, database_port, temporary_database

UPGRADE = ("schema", "--include-business-configuration", "--confirm-stopped")


@pytest.fixture
def target(tmp_path):
    name = "upgrade_" + uuid4().hex
    port = database_port("TEST_POSTGRES_PORT")
    env = {
        "PYTHON_DOTENV_DISABLED": "1", "APP_ENV": "test", "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": str(port), "POSTGRES_DATABASE": name, "POSTGRES_USER": "cutting_migrator",
        "POSTGRES_PASSWORD": "p5-migrator-test-only",
    }
    with temporary_database(name, port), PostgresDatabase(read_deployment(tmp_path, env)) as database:
        yield database, env


def command(env, *args, root=ROOT, expected=0):
    result = subprocess.run(
        [sys.executable, str(root / "scripts/manage_postgres.py"), *args],
        cwd=root, env=env, capture_output=True, text=True, timeout=25,
    )
    assert result.returncode == expected, result.stderr
    if expected == 0:
        return json.loads(result.stdout)["postgres_versions"]


def install_history(database, env, version):
    assert command(env, "schema")[-1]["version"] == "016_automation_report_window"
    with database.connect() as conn:
        for name in VERSIONS[16:version]:
            script = (DIRECTORY / f"{name}.sql").read_bytes()
            conn.execute(script.decode(), prepare=False)
            conn.execute(
                "INSERT INTO _postgres_schema_migrations VALUES (%s, %s, CURRENT_TIMESTAMP::text)",
                (name, sha256(script).hexdigest()),
            )
        conn.execute("INSERT INTO llm_usage_totals(id) VALUES (1)")


@pytest.mark.parametrize("version", [16, 17, 18, 19, 20, 21, 22])
def test_upgrade_preserves_history_and_grants_runtime_access(target, version):
    database, env = target
    install_history(database, env, version)
    if version == 21:
        with database.connect() as conn:
            conn.execute("""INSERT INTO pdm_catalog_projects VALUES ('P1', 'Ship', NULL, '{}')""")
            conn.execute("""INSERT INTO pdm_catalog_directories
                (project_id, catalog_id, title, payload) VALUES ('P1', 'C1', 'Cutting', '{}')""")
            conn.execute("""INSERT INTO pdm_catalog_files
                (document_id, project_id, catalog_id, document_no, version_id, payload)
                VALUES ('D1', 'P1', 'C1', 'plate.gen', 'V3', '{"file_path":"P1/plate.gen"}')""")
    previous = command(env, "status")
    assert previous[-1]["version"] == VERSIONS[version - 1]
    upgraded = command(env, *UPGRADE)
    assert upgraded[:version] == previous
    assert upgraded[-1]["version"] == "023_access_roles"
    assert command(env, *UPGRADE) == upgraded
    with database.connect() as conn:
        assert conn.execute("SELECT id FROM llm_usage_totals").fetchone()["id"] == 1
        if version == 21:
            file = conn.execute("SELECT * FROM pdm_catalog_files WHERE document_id='D1'").fetchone()
            assert file["catalog_revision"] == 0 and file["version_id"] == "V3"
            assert file["payload"]["file_path"] == "P1/plate.gen"
        for table in ("app_state.pdm_project_preferences", "app_state.project_issues", "app_state.access_roles"):
            for permission in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert conn.execute(
                    "SELECT has_table_privilege('cutting_app', %s, %s) AS allowed",
                    (table, permission),
                ).fetchone()["allowed"]


def test_failed_runtime_grant_keeps_previous_schema(target, tmp_path):
    database, env = target
    install_history(database, env, 19)
    (tmp_path / "backend").symlink_to(ROOT / "backend", target_is_directory=True)
    (tmp_path / "scripts/postgres").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/manage_postgres.py", tmp_path / "scripts")
    (tmp_path / "scripts/postgres/grant_runtime.sql").write_text(
        "GRANT SELECT ON app_state.missing_table TO cutting_app;"
    )
    command(env, *UPGRADE, root=tmp_path, expected=1)
    assert command(env, "status")[-1]["version"] == "019_report_sources"


def test_stopped_legacy_import_and_rollback_export_verified_settings(target, tmp_path, monkeypatch, capsys):
    from scripts.manage_postgres import main

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import legacy_configuration_capture as capture

    database, env = target
    install_history(database, env, 16)
    # Model only Linux procfs. The archived P2 modules must match the production capture fingerprints.
    proc = tmp_path / "proc"
    boot = proc / "sys/kernel/random/boot_id"
    boot.parent.mkdir(parents=True)
    boot.write_text("test-boot")
    monkeypatch.setattr(capture, "PROC", proc)
    old = tmp_path / "legacy"
    (old / "data").mkdir(parents=True)
    modules = old / "backend/app"
    modules.mkdir(parents=True)
    for name in capture.P2:
        shutil.copy(ROOT / f"backend/tests/fixtures/p2/{name}.py.fixture", modules / f"{name}.py")
    settings = configuration(old)
    legacy = {
        **{k: v for k, v in env.items() if k.startswith("POSTGRES_")},
        "POSTGRES_USER": "cutting_app", "POSTGRES_PASSWORD": "p5-app-test-only",
        "APP_DATA_SOURCE_MODE": "demo", "PRODUCTION_LINES_JSON": settings.production_lines_json,
        "DATABASE_SOURCES_JSON": settings.database_sources_json,
    }
    path = tmp_path / "capture.json"
    capture.private_output(path, {
        "version": 1, "boot": "test-boot", "environment": legacy, "root": str(old),
        "root_id": [old.stat().st_dev, old.stat().st_ino], "files": {".env": None, "data/settings.env": None},
        "group": {role: [pid, 999] for pid, role in enumerate(sorted(capture.ROLES | {"supervisor"}), 300)},
        "docker": None, "code": capture.code_identity(old / "backend"),
    })
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def maintenance(action, *args):
        result = main([action, "--legacy-capture", str(path), *args])
        out, err = capsys.readouterr()
        assert result == 0, err
        return json.loads(out)

    assert maintenance("config-precheck")["migration_requires_schema"]
    command(env, *UPGRADE)
    assert maintenance("config-migrate")["state"] == "verified"
    output = tmp_path / "export"
    result = maintenance("config-rollback", "--output", str(output), "--rollback-schema", "--confirm-stopped")
    assert result == {"state": "rolled_back", "revision": 1}
    exported = output / "data/settings.env"
    assert exported.stat().st_mode & 0o777 == 0o600
    assert not (old / "data/settings.env").exists()
    recorded = capture.read_capture(path)
    assert recorded.settings.energy_api_base_url
    assert recorded.settings.file_http_base_url
    assert recorded.settings.file_server_host
    assert recorded.replay_export(exported.read_text()) == recorded.configuration
    with database.connect() as conn:
        validate_predecessor_schema(conn)
        assert conn.execute("SELECT id FROM llm_usage_totals").fetchone()["id"] == 1
