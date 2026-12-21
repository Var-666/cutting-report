import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from scripts import build_docker_package as packager
from app.models.business_configuration import BusinessConfiguration
from app.services.file_source import build_file_source
from tests.site import configuration

ROOT = Path(__file__).resolve().parents[3]


def test_new_deployment_requires_explicit_external_addresses(tmp_path):
    settings = configuration(tmp_path)
    assert settings.energy_api_base_url == settings.file_http_base_url == settings.file_server_host == ""
    config = BusinessConfiguration.from_settings(settings).with_changes({
        "energy_api_username": "meter", "energy_api_password": "test-only", "file_source_mode": "http",
    })
    missing = config.to_settings(settings)
    assert not missing.energy_api_enabled
    assert not build_file_source(missing).status()["enabled"]

    stored = config.with_changes({
        "energy_api_base_url": "https://meter.example.com",
        "file_http_base_url": "https://files.example.com",
        "file_server_host": "storage.example.com",
    }).to_storage()
    loaded = BusinessConfiguration.from_storage(stored).to_settings(settings)
    assert loaded.energy_api_enabled
    assert build_file_source(loaded).status()["enabled"]
    assert loaded.file_server_host == "storage.example.com"


def compose_config(*, offline=False, tools=False):
    command = [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "-p",
        "cutting-test-contract",
        "-f",
        "compose.yaml",
    ]
    if offline:
        command += ["-f", "compose.offline.yaml"]
    if tools:
        command += ["--profile", "tools"]
    return json.loads(
        subprocess.check_output(
            [*command, "config", "--no-env-resolution", "--format", "json"],
            cwd=ROOT,
            env={**os.environ, "COMPOSE_PROFILES": ""},
        )
    )["services"]


@pytest.fixture(scope="module")
def deployment_models():
    return compose_config(), compose_config(offline=True, tools=True)


def test_online_and_offline_resolve_the_same_postgres_release(deployment_models):
    online, offline = deployment_models
    assert online["postgres"]["image"].startswith(offline["postgres"]["image"] + "@sha256:")
    assert offline["postgres"]["pull_policy"] == "never"


def test_application_roles_use_the_supervisor_and_tools_are_opt_in(deployment_models):
    online, offline = deployment_models
    assert set(online) == {"app", "postgres"}
    assert set(offline) == {"app", "postgres", "migrate"}
    app = online["app"]
    assert app["command"] == ["python", "-m", "app.docker_runtime", "--host", "0.0.0.0"]
    assert app["init"] is True
    assert app["healthcheck"]["test"] == ["CMD", "python", "-m", "app.docker_runtime", "--health"]
    assert offline["app"]["command"] == app["command"]
    assert offline["migrate"]["profiles"] == ["tools"]
    env = offline["migrate"]["environment"]
    for key in ("APP_ENV", "TZ", "PYTHONPATH"):
        assert env[key] == app["environment"][key]
    assert env["POSTGRES_USER"] == "cutting_migrator"
    assert app["environment"]["POSTGRES_USER"] == "cutting_app"
    for key in ("POSTGRES_BOOTSTRAP_PASSWORD", "POSTGRES_APP_PASSWORD", "POSTGRES_MIGRATOR_PASSWORD"):
        assert env[key] == app["environment"][key] == ""


def test_offline_application_mounts_runtime_assets_read_only(deployment_models):
    _, offline = deployment_models
    for service in ("app", "migrate"):
        binds = {
            volume["target"]: volume for volume in offline[service]["volumes"] if volume["type"] == "bind"
        }
        assert "/app/backend" in binds
        assert all(volume["read_only"] for volume in binds.values())
    assert "/app/scripts/reconcile_cutting_completion_dates.py" in {
        volume["target"] for volume in offline["app"]["volumes"]
    }


@pytest.fixture
def package_root(tmp_path):
    required = (
        "backend/app/docker_runtime.py",
        "backend/app/worker.py",
        "backend/app/database/coordination.py",
        "backend/app/api/workloads.py",
        "backend/app/scheduler.py",
        "backend/app/automation_worker.py",
        "frontend/dist/index.html",
        "vendor/echarts.min.js",
        "frontend/dist/licenses/shadcn-vue/LICENSE",
        "backend/app/modules/energy/routes.py",
        "backend/app/modules/energy/repository.py",
        "backend/app/modules/energy/periods.py",
        "frontend/src/views/EnergyPeriodReportView.vue",
        "backend/app/database/downloads.py",
        "backend/app/services/file_download_service.py",
        "frontend/src/views/CuttingDispatchView.vue",
        "backend/app/modules/welding/routes.py",
        "backend/app/modules/welding/repository.py",
        "backend/app/modules/welding/service.py",
        "frontend/src/views/WeldingReportView.vue",
        "frontend/src/components/ui/LICENSE",
    )
    for name in (*packager.FILES, *required):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".md":
            shutil.copyfile(ROOT / name, path)
        else:
            path.write_bytes(b"fixture")
    for name in ("vue", "vue-router", "echarts", "zrender", "tslib", "reka-ui", "@lucide/vue", "pinia"):
        path = tmp_path / "frontend/dist/licenses" / name / "LICENSE"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"{name} license".encode())
    (tmp_path / ".env").write_bytes(b"APP_ENV=development\n")
    (tmp_path / "frontend/src/.env.production").write_bytes(b"TEST_PASSWORD=fixture\n")
    (tmp_path / "frontend/dist/data.db").write_bytes(b"runtime data")
    (tmp_path / "frontend/dist/assets").mkdir()
    (tmp_path / "frontend/dist/assets/app.js").write_bytes(b"asset")
    (tmp_path / "frontend/dist/assets/app.js.map").write_bytes(b"sourcemap")
    old_catalog = tmp_path / "backend/app/configuration/devices.json"
    old_catalog.parent.mkdir(parents=True)
    old_catalog.write_bytes(b"site legacy catalog")
    return tmp_path


def test_archive_has_manifest_and_does_not_replace_existing_release(package_root):
    result = packager.build_package(package_root, "test-release")
    original = result.read_bytes()
    with zipfile.ZipFile(result) as archive:
        manifest = json.loads(archive.read("test-release/PACKAGE-MANIFEST.json"))
        assert manifest["offline_image_included"] is False
        assert manifest["deployment_env_included"] is False
        assert set(manifest["files"]) == {
            name.removeprefix("test-release/")
            for name in archive.namelist()
            if name != "test-release/PACKAGE-MANIFEST.json"
        }
        for path, expected in manifest["files"].items():
            assert hashlib.sha256(archive.read("test-release/" + path)).hexdigest() == expected
        assert "test-release/.env" not in archive.namelist()
    with pytest.raises(FileExistsError):
        packager.build_package(package_root, "test-release")
    assert result.read_bytes() == original


def test_archive_excludes_private_environment_even_if_present(package_root):
    canary = b"fixture-private-configuration-canary"
    for name in (".env", ".env.deploy", "backend/app/site.env", "frontend/dist/.env.production"):
        (package_root / name).write_bytes(canary)
    result = packager.build_package(package_root, "test-with-env")
    assert result.stat().st_mode & 0o777 == 0o600
    with zipfile.ZipFile(result) as archive:
        assert "test-with-env/.env.example" in archive.namelist()
        for path in archive.namelist():
            assert canary not in archive.read(path)
        manifest = json.loads(archive.read("test-with-env/PACKAGE-MANIFEST.json"))
        assert manifest["deployment_env_included"] is False
        assert all(
            key not in manifest["files"]
            for key in (".env", ".env.deploy", "backend/app/site.env", "frontend/dist/.env.production")
        )


def test_legacy_capture_preserves_explicit_addresses_and_blanks(tmp_path, monkeypatch):
    from scripts import legacy_configuration_capture as capture

    proc = tmp_path / "proc"
    boot = proc / "sys/kernel/random/boot_id"
    boot.parent.mkdir(parents=True)
    boot.write_text("test-boot")
    monkeypatch.setattr(capture, "PROC", proc)
    settings = configuration(tmp_path)
    fixture = ROOT / "backend/tests/fixtures/p2/config.py.fixture"
    defaults = capture.address_defaults(fixture)
    path = tmp_path / "capture.json"
    capture.private_output(path, {
        "version": 1, "boot": "test-boot", "root": str(tmp_path),
        "group": {role: [pid, 999] for pid, role in enumerate(sorted(capture.ROLES | {"supervisor"}), 300)},
        "environment": {
            "APP_DATA_SOURCE_MODE": "demo", "PRODUCTION_LINES_JSON": settings.production_lines_json,
            "DATABASE_SOURCES_JSON": settings.database_sources_json,
            "ENERGY_API_USERNAME": "meter", "ENERGY_API_PASSWORD": "test-only",
            "FILE_HTTP_BASE_URL": "https://files.example.com",
        },
        "files": {".env": None, "data/settings.env": "FILE_SERVER_HOST=\n"},
        "code": {key: sorted(digests)[0] for key, digests in capture.P2.items()},
        "address_defaults": defaults,
    })
    recorded = capture.read_capture(path)
    assert recorded.settings.energy_api_enabled
    assert recorded.settings.energy_api_base_url == defaults["ENERGY_API_BASE_URL"]
    assert recorded.settings.file_http_base_url == "https://files.example.com"
    assert recorded.settings.file_server_host == ""
    replay = recorded.replay_export("POSTGRES_HOST=localhost\nENERGY_API_BASE_URL=\n")
    assert not replay.to_settings(recorded.settings).energy_api_enabled
