import importlib.util
import json
import os
from pathlib import Path
import zipfile

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("build_docker_package", ROOT / "scripts/build_docker_package.py")
packager = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packager)


def test_frontend_delivery_uses_the_pinned_pnpm_and_one_frozen_lockfile():
    manager = json.loads((ROOT / 'frontend/package.json').read_text())['packageManager']
    assert manager.startswith('pnpm@')
    assert f'npm install --global {manager}' in (ROOT / 'Dockerfile').read_text()
    for name in ('Dockerfile', '.github/workflows/frontend.yml', '.github/workflows/api-contracts.yml'):
        source = (ROOT / name).read_text()
        assert 'pnpm install --frozen-lockfile' in source, name
        assert 'frontend/pnpm-lock.yaml' in source, name
        assert 'npm ci' not in source and 'frontend/package-lock.json' not in source, name
        if name.endswith('.yml'):
            workflow = yaml.safe_load(source)
            for job in workflow['jobs'].values():
                steps = job['steps']
                pnpm_step = next(i for i, step in enumerate(steps) if step.get('uses', '').startswith('pnpm/action-setup@'))
                node_step = next(i for i, step in enumerate(steps) if step.get('uses', '').startswith('actions/setup-node@'))
                assert pnpm_step < node_step
                assert steps[pnpm_step]['with']['package_json_file'] == 'frontend/package.json'
                assert steps[node_step]['with']['cache'] == 'pnpm'
    assert {'frontend/pnpm-lock.yaml', 'frontend/pnpm-workspace.yaml'} <= set(packager.FILES)
    assert 'frontend/package-lock.json' not in packager.FILES
    assert not (ROOT / 'frontend/package-lock.json').exists()


def test_offline_postgres_uses_the_exported_version_tag_without_pulling():
    base = yaml.safe_load((ROOT / 'compose.yaml').read_text())['services']['postgres']
    offline = yaml.safe_load((ROOT / 'compose.offline.yaml').read_text())['services']['postgres']
    assert base['image'].startswith(offline['image'] + '@sha256:')
    assert offline['pull_policy'] == 'never'


def test_compose_runs_one_supervised_app_and_keeps_migration_opt_in():
    base = yaml.safe_load((ROOT / 'compose.yaml').read_text())['services']
    offline = yaml.safe_load((ROOT / 'compose.offline.yaml').read_text())['services']
    assert set(base) == set(offline) == {'app', 'postgres', 'migrate'}
    assert base['app']['command'] == ['python', '-m', 'app.docker_runtime']
    assert base['app']['healthcheck']['test'] == ['CMD', 'python', '-m', 'app.docker_runtime', '--health']
    assert base['app']['init'] is True
    assert base['migrate']['profiles'] == ['tools']
    assert './backend:/app/backend:ro,z' in offline['app']['volumes']


def test_completion_date_reconciliation_is_available_in_image_and_offline_package():
    script = 'scripts/reconcile_cutting_completion_dates.py'
    assert script in packager.FILES
    assert f'COPY --chown=app:app {script} ./{script}' in (ROOT / 'Dockerfile').read_text()
    app = yaml.safe_load((ROOT / 'compose.offline.yaml').read_text())['services']['app']
    assert f'./{script}:/app/{script}:ro,z' in app['volumes']


@pytest.mark.parametrize("name", [
    "backend/app/__pycache__/config.pyc", "frontend/src/.env", "frontend/src/.env.production",
    "frontend/public/TASK.xlsx", "frontend/dist/data.db", "frontend/dist/app.js.map",
    "frontend/node_modules/vue/index.js", "backend/app/.DS_Store",
])
def test_excludes_sensitive_or_generated_files(name):
    assert not packager.is_allowed(Path(name))


@pytest.mark.parametrize("name", [".env.example", "backend/app/modules/energy/routes.py", "frontend/dist/assets/app.js"])
def test_allows_required_files(name):
    assert packager.is_allowed(Path(name))


def test_source_package_keeps_soybean_build_configuration_and_license(tmp_path):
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
    removed = (
        "scripts/migrate_database.py", "scripts/migrate_sqlite_to_postgres.py",
        "scripts/linux/upgrade_offline_docker.sh", "scripts/linux/resume_sqlite_upgrade.sh",
        "START_DOCKER.bat", "scripts/windows/install_windows.bat", "scripts/windows/start_windows.bat",
        "docs/deployment/WINDOWS部署说明.md",
        "docs/project/README.md",
        "docs/project/changelog.md",
        "docs/project/optimization.md",
        "docs/project/multi-device-isolation.md",
        "docs/design/SQLite仓储与事务设计.md",
        "docs/deployment/20261105服务器更新说明.md",
        "docs/deployment/20261106服务器更新说明.md",
    )
    assert not set(removed).intersection(packager.FILES)
    for name in packager.FILES:
        assert (ROOT / name).is_file(), name
    for name in (*packager.FILES, *required):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture")
    for name in ("vue", "vue-router", "echarts", "zrender", "tslib", "naive-ui", "pinia"):
        path = tmp_path / "frontend/dist/licenses" / name / "LICENSE"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name} license")

    payload = packager.collect_files(tmp_path)
    assert not set(removed).intersection(payload)
    assert payload["scripts/linux/start_kylin.sh"] == b"fixture"
    assert payload["scripts/linux/start_offline_docker.sh"] == b"fixture"
    assert payload["frontend/uno.config.ts"] == b"fixture"
    assert payload["frontend/src/vendor/soybean-admin/LICENSE"] == b"fixture"
    assert payload["frontend/dist/licenses/soybean-admin/LICENSE"] == b"fixture"
    assert payload["licenses/naive-ui/LICENSE"] == b"naive-ui license"
    assert payload["licenses/pinia/LICENSE"] == b"pinia license"
    assert payload['scripts/check_welding.py'] == b'fixture'
    assert payload['scripts/export_api_contracts.py'] == b'fixture'
    assert payload['scripts/manage_postgres.py'] == b'fixture'
    assert payload['docs/project/welding-integration.md'] == b'fixture'
    assert payload['docs/project/multi-line-report-data.md'] == b'fixture'
    assert payload['backend/app/modules/welding/routes.py'] == b'fixture'
    for name in (
        "docs/deployment/配置参考.md", "docs/project/功能与接口参考.md", "docs/README.md",
        "AGENTS.md", "docs/project/architecture.md", "docs/project/progress.md",
        "docs/project/ui-refactor-verification.md",
        "docs/design/API契约与迁移约定.md",
        "docs/design/PDM对接接口.md",
    ):
        assert payload[name] == b"fixture"


def test_archive_has_manifest_and_does_not_replace_existing_release(tmp_path, monkeypatch):
    payload = {"backend/app/modules/energy/routes.py": b"# feature\n", ".env.example": b"PASSWORD=\n"}
    monkeypatch.setattr(packager, "collect_files", lambda root: payload.copy())
    result = packager.build_package(tmp_path, "test-release")
    original = result.read_bytes()
    with zipfile.ZipFile(result) as archive:
        manifest = json.loads(archive.read("test-release/PACKAGE-MANIFEST.json"))
        assert manifest["offline_image_included"] is False
        assert manifest["deployment_env_included"] is False
        for path, expected in manifest["files"].items():
            assert packager.hashlib.sha256(archive.read("test-release/" + path)).hexdigest() == expected
        assert "test-release/.env" not in archive.namelist()
    with pytest.raises(FileExistsError):
        packager.build_package(tmp_path, "test-release")
    assert result.read_bytes() == original


def test_archive_maps_local_deployment_env_to_root_env(tmp_path, monkeypatch):
    deployment_env = b"APP_ENV=production\nDOCKER_PORT=8088\n"
    (tmp_path / ".env.deploy").write_bytes(deployment_env)
    monkeypatch.setattr(packager, "collect_files", lambda root: {".env.example": b"APP_ENV=development\n"})

    previous_umask = os.umask(0o022)
    try:
        result = packager.build_package(tmp_path, "test-with-env")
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
        assert manifest["files"][".env"] == packager.hashlib.sha256(deployment_env).hexdigest()


@pytest.mark.parametrize("name", ["../bad", "a/b", "", "a\\b"])
def test_rejects_path_traversal(tmp_path, name):
    with pytest.raises(ValueError):
        packager.build_package(tmp_path, name)
