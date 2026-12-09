import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("build_docker_package", ROOT / "scripts/build_docker_package.py")
packager = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packager)


def test_docker_build_context_excludes_deployment_credentials(tmp_path):
    context = tmp_path / "context"
    context.mkdir()
    shutil.copyfile(ROOT / ".dockerignore", context / ".dockerignore")
    for name in (".env", ".env.deploy", ".env.production", ".env.example"):
        (context / name).touch()
    exported = tmp_path / "exported"
    subprocess.run(
        ["docker", "build", "--output", str(exported), "-f", "-", str(context)],
        input="FROM scratch\nCOPY . /release/\n", text=True, check=True, capture_output=True,
    )
    assert {path.name for path in (exported / "release").glob(".env*")} == {".env.example"}


@pytest.fixture
def package_root(tmp_path):
    required = (
        "backend/app/docker_runtime.py", "backend/app/worker.py", "backend/app/database/coordination.py",
        "backend/app/api/workloads.py",
        "backend/app/scheduler.py", "backend/app/automation_worker.py",
        "frontend/dist/index.html", "vendor/echarts.min.js",
        "frontend/dist/licenses/soybean-admin/LICENSE",
        "backend/app/modules/energy/routes.py", "backend/app/modules/energy/repository.py",
        "backend/app/modules/energy/periods.py",
        "frontend/src/views/EnergyPeriodReportView.vue",
        "backend/app/api/downloads.py", "backend/app/database/downloads.py",
        "backend/app/services/file_download_service.py",
        "frontend/src/views/CuttingDispatchView.vue",
        "backend/app/modules/welding/routes.py", "backend/app/modules/welding/repository.py",
        "backend/app/modules/welding/service.py", "frontend/src/views/WeldingReportView.vue",
        "frontend/src/vendor/soybean-admin/LICENSE",
    )
    for name in (*packager.FILES, *required):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    for name in ("vue", "vue-router", "echarts", "zrender", "tslib", "naive-ui", "pinia"):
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


def test_source_package_keeps_soybean_build_configuration_and_license(package_root):
    result = packager.build_package(package_root, "source-release")
    with zipfile.ZipFile(result) as archive:
        files = {name.removeprefix("source-release/") for name in archive.namelist()}
        assert {
            ".env.example", "frontend/uno.config.ts", "frontend/dist/index.html", "frontend/dist/assets/app.js",
            "backend/app/modules/energy/routes.py",
            "frontend/src/vendor/soybean-admin/LICENSE", "frontend/dist/licenses/soybean-admin/LICENSE",
            "backend/pyproject.toml", "backend/uv.lock", "backend/.python-version",
            "frontend/pnpm-lock.yaml", "frontend/pnpm-workspace.yaml",
        } <= files
        for name in ("naive-ui", "pinia"):
            assert archive.read(f"source-release/licenses/{name}/LICENSE") == f"{name} license".encode()
        assert not {".env", "frontend/src/.env.production", "frontend/dist/data.db",
                    "frontend/dist/assets/app.js.map", "frontend/package-lock.json"}.intersection(files)
        assert "backend/app/configuration/devices.json" not in files
        assert not any(name.startswith("backend/requirements") for name in files)


def test_archive_has_manifest_and_does_not_replace_existing_release(package_root):
    result = packager.build_package(package_root, "test-release")
    original = result.read_bytes()
    with zipfile.ZipFile(result) as archive:
        manifest = json.loads(archive.read("test-release/PACKAGE-MANIFEST.json"))
        assert manifest["offline_image_included"] is False
        assert manifest["deployment_env_included"] is False
        assert set(manifest["files"]) == {
            name.removeprefix("test-release/") for name in archive.namelist()
            if name != "test-release/PACKAGE-MANIFEST.json"
        }
        for path, expected in manifest["files"].items():
            assert hashlib.sha256(archive.read("test-release/" + path)).hexdigest() == expected
        assert "test-release/.env" not in archive.namelist()
    with pytest.raises(FileExistsError):
        packager.build_package(package_root, "test-release")
    assert result.read_bytes() == original


def test_archive_maps_local_deployment_env_to_root_env(package_root):
    deployment_env = b"APP_ENV=production\nDOCKER_PORT=8088\n"
    (package_root / ".env.deploy").write_bytes(deployment_env)

    previous_umask = os.umask(0o022)
    try:
        result = packager.build_package(package_root, "test-with-env")
    finally:
        os.umask(previous_umask)

    assert result.stat().st_mode & 0o777 == 0o600
    with zipfile.ZipFile(result) as archive:
        names = archive.namelist()
        assert "test-with-env/.env" in names
        assert "test-with-env/.env.deploy" not in names
        assert archive.read("test-with-env/.env") == deployment_env
        assert archive.getinfo("test-with-env/.env").external_attr >> 16 == 0o600
        manifest = json.loads(archive.read("test-with-env/PACKAGE-MANIFEST.json"))
        assert manifest["deployment_env_included"] is True
        assert manifest["files"][".env"] == hashlib.sha256(deployment_env).hexdigest()


@pytest.mark.parametrize("name", ["../bad", "a/b", "", "a\\b"])
def test_rejects_path_traversal(tmp_path, name):
    with pytest.raises(ValueError):
        packager.build_package(tmp_path, name)
