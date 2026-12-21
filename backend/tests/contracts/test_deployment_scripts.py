"""Exercise deployment entry points in disposable directories, without touching a running stack."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import docker_runtime

ROOT = Path(__file__).resolve().parents[3]


def executable(path, body):
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
    path.chmod(0o755)


@pytest.fixture
def release(tmp_path, monkeypatch):
    root = tmp_path / "candidate"
    shutil.copytree(ROOT / "scripts/linux", root / "scripts/linux")
    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHON_BIN", sys.executable)
    monkeypatch.setenv("UV_BIN", str(tools / "uv"))
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    # Emulate the Linux host and Docker boundary only. All six scripts run unchanged.
    executable(tools / "id", "echo 0")
    executable(tools / "uname", 'if [[ $1 = -m ]]; then echo x86_64; else echo Linux; fi')
    executable(tools / "flock", '[[ $* = "-n 9" ]]')
    executable(tools / "docker", r'''
echo "$*" >> "$CALLS"
case "$1" in
  inspect)
    case "$3" in
      *compose.project*) echo cutting-report ;;
      */var/lib/postgresql*) echo cutting-report_postgres_data ;;
      *) for name in data logs reports; do
           if [[ $3 = *"/app/$name"* ]]; then echo "cutting-report_cutting_$name"; fi
         done ;;
    esac ;;
  compose)
    shift
    while [[ $1 = -f ]]; do shift 2; done
    case "$1" in
      config) if [[ $2 = --images ]]; then echo fixture:local; else printf 'app\nworker\npostgres\n'; fi ;;
      ps) if [[ $* = *-q* ]]; then echo "container-${!#}"; fi ;;
      run) [[ ${!#} = readiness && $FAIL != readiness ]] ;;
      exec) if [[ $FAIL != dump ]]; then echo pg-backup; fi ;;
      up) [[ ${!#} != app || $FAIL != start ]] ;;
      stop|build) ;;
      *) exit 90 ;;
    esac ;;
  run)
    if [[ $* = *--entrypoint* ]]; then
      [[ $FAIL != image ]]
    elif [[ $* = *:/backup:z* ]]; then
      for arg in "$@"; do
        if [[ $arg = *:/backup:z && $FAIL != files ]]; then
          echo backup > "${arg%:/backup:z}/app-files.tgz"
        fi
      done
    else
      cat >/dev/null
      [[ $FAIL != manifest ]]
    fi ;;
  *) exit 91 ;;
esac
''')
    for directory in (root, tmp_path / "old"):
        directory.mkdir(exist_ok=True)
        (directory / ".env").write_text("APP_ENV=test\n")
        for name in ("compose.yaml", "compose.offline.yaml"):
            shutil.copyfile(ROOT / name, directory / name)
    (root / "PACKAGE-MANIFEST.json").write_text('{"files":{}}')
    return root


def run_script(root, script, *args, fail=""):
    calls = root.parent / "calls"
    calls.write_text("")
    result = subprocess.run(
        ["bash", str(root / "scripts/linux" / script), *map(str, args)],
        cwd=root.parent, env={**os.environ, "FAIL": fail}, timeout=15, capture_output=True, text=True,
    )
    return result, calls.read_text().splitlines()


def assert_offline(calls):
    for call in calls:
        tokens = call.split()
        assert "build" not in tokens
        if "run" in tokens or "up" in tokens:
            assert "--pull never" in call
        if "up" in tokens:
            assert "--no-build" in tokens


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("fail", ["readiness", ""])
def test_start_checks_readiness_before_replacing_app(release, offline, fail):
    script = "start_offline_docker.sh" if offline else "start_docker.sh"
    result, calls = run_script(release, script, fail=fail)
    if offline:
        assert_offline(calls)
    else:
        assert calls[0] == "compose build app"
    probe = next(i for i, cmd in enumerate(calls) if cmd.endswith("manage_postgres.py readiness"))
    starts = [i for i, cmd in enumerate(calls) if " up " in cmd and cmd.endswith(" app")]
    if fail:
        assert result.returncode != 0 and not starts
    else:
        assert result.returncode == 0, result.stderr
        assert len(starts) == 1 and starts[0] > probe
        assert "--wait" in calls[starts[0]]


def test_offline_image_mismatch_stops_before_starting_any_service(release):
    result, calls = run_script(release, "start_offline_docker.sh", fail="image")
    assert result.returncode != 0
    assert_offline(calls)
    assert len(calls) == 2
    assert calls[-1].startswith("run ") and "--network none" in calls[-1]
    assert ".env" not in calls[-1]


@pytest.mark.parametrize("fail", ["manifest", "readiness", "dump", "files", "start", ""])
def test_offline_upgrade_preserves_old_services_or_backups_on_failure(release, fail):
    backups = release.parent / "backups"
    backups.mkdir()
    old = release.parent / "old"
    result, calls = run_script(release, "update_offline_docker.sh", old, backups, fail=fail)
    assert (result.returncode != 0) == bool(fail), result.stderr
    assert_offline(calls)
    stops = [cmd for cmd in calls if " stop " in cmd]
    starts = [cmd for cmd in calls if " up " in cmd and cmd.endswith(" app")]
    folders = list(backups.glob("cutting-before-update-*"))
    if fail in ("manifest", "readiness"):
        assert not stops and not starts and not folders
        assert any(":/release:ro" in cmd for cmd in calls)
        assert any(cmd.endswith(" readiness") for cmd in calls) == (fail == "readiness")
        return
    assert stops[0].endswith(" stop app worker") and str(old) in stops[0]
    (backup,) = folders
    assert (backup / "env.before").read_bytes() == (old / ".env").read_bytes()
    if fail in ("dump", "files"):
        assert not starts and len(stops) == 1
        assert (backup / "postgres.dump").stat().st_size == (0 if fail == "dump" else len(b"pg-backup\n"))
        return
    assert (backup / "postgres.dump").read_text() == "pg-backup\n"
    assert (backup / "app-files.tgz").stat().st_size
    assert len(starts) == 1
    if fail == "start":
        assert stops[-1].endswith(" stop app") and str(release) in stops[-1]
        assert calls.index(stops[-1]) > calls.index(starts[0])
    else:
        assert len(stops) == 1


def test_container_entrypoint_refuses_bad_dependency_manifest(release):
    executable(release.parent / "tools/sha256sum", '[[ $* = "--check --status /opt/python-project.sha256" && $FAIL != image ]]')
    target = release / "started"
    failed, _ = run_script(release, "docker_entrypoint.sh", "touch", target, fail="image")
    assert failed.returncode != 0 and not target.exists()
    ready, _ = run_script(release, "docker_entrypoint.sh", "touch", target)
    assert ready.returncode == 0 and target.exists()


def test_native_install_creates_private_template_and_preserves_existing_env(release):
    (release / ".env").unlink()
    template = release / "docs/deployment/deployment.example"
    template.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "docs/deployment/deployment.example", template)
    executable(release.parent / "tools/uv", r'''
[[ $1 = sync && $* = *"--locked"* ]]
mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
ln -sf "$PYTHON_BIN" "$UV_PROJECT_ENVIRONMENT/bin/python"
''')
    # Stand in for the external browser installer, leaving the actual Python and shell intact.
    (release / "playwright.py").write_text("import sys\nassert sys.argv[1:] == ['install', 'chromium']\n")
    installed, _ = run_script(release, "install_kylin.sh")
    assert installed.returncode == 0, installed.stderr
    env = release / ".env"
    assert env.read_bytes() == template.read_bytes()
    assert env.stat().st_mode & 0o777 == 0o600
    env.write_text("APP_ENV=test\n")
    repeated, _ = run_script(release, "install_kylin.sh")
    assert repeated.returncode == 0, repeated.stderr
    assert env.read_text() == "APP_ENV=test\n"


def test_native_start_requires_install_and_passes_health_flag(release):
    missing, _ = run_script(release, "start_kylin.sh")
    assert missing.returncode != 0
    python = release / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    executable(python, 'echo "$PYTHONPATH $*"')
    ready, _ = run_script(release, "start_kylin.sh", "--health")
    assert ready.returncode == 0
    assert ready.stdout.strip() == f"{release}/backend -m app.docker_runtime --health"


@pytest.mark.parametrize("args, host", [([], "127.0.0.1"), (["--host", "0.0.0.0"], "0.0.0.0")])
def test_supervisor_passes_expected_address_to_web_server(monkeypatch, args, host):
    commands = []

    def launch(command, **kwargs):
        commands.append(command)
        raise OSError("stop before starting a real web server")

    monkeypatch.setattr(sys, "argv", ["docker_runtime", *args])
    monkeypatch.setattr(subprocess, "Popen", launch)
    with pytest.raises(OSError, match="stop before"):
        docker_runtime.main()
    (web,) = commands
    assert "uvicorn" in web
    assert web[web.index("--host") + 1] == host
    assert web[web.index("--port") + 1] == "8000"
