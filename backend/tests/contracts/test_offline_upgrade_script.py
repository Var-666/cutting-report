"""Exercise the maintenance shell flow with a Docker CLI stand-in, never production."""
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def upgrade(tmp_path):
    new = tmp_path / 'new package'
    old = tmp_path / 'old package'
    backups = tmp_path / 'backups'
    binary = tmp_path / 'bin'
    for folder in (new / 'scripts/linux', new / 'images', old, backups, binary):
        folder.mkdir(parents=True, exist_ok=True)
    for folder in (new, old):
        (folder / '.env').write_text('PRIVATE=test-only\n')
        (folder / 'compose.yaml').write_text('name: cutting-report\n')
        (folder / 'compose.offline.yaml').write_text('services: {}\n')
    (new / 'SHA256SUMS').write_text('fixture\n')
    (new / 'images/runtime.tar.gz').write_bytes(b'archive stand-in')
    update_script = new / 'scripts/linux/update_offline_docker.sh'
    shutil.copy(ROOT / 'scripts/linux/update_offline_docker.sh', update_script)
    shutil.copy(ROOT / 'scripts/linux/start_offline_docker.sh', new / 'scripts/linux')
    log = tmp_path / 'calls.jsonl'
    env = {**os.environ, 'PATH': str(binary) + os.pathsep + os.environ['PATH'],
           'UPGRADE_TEST_LOG': str(log), 'UPGRADE_TEST_OLD': str(old),
           'UPGRADE_TEST_NEW': str(new),
           'UPGRADE_TEST_ROOT': str(tmp_path)}
    for command, source in {
        'uname': '#!/bin/sh\nif [ "$1" = -s ]; then echo Linux; else echo x86_64; fi\n',
        'id': '#!/bin/sh\necho 0\n',
        'flock': '#!/bin/sh\nexit 0\n',
        'sha256sum': '#!/bin/sh\nexit "${UPGRADE_TEST_CHECKSUM_FAILURE:-0}"\n',
    }.items():
        path = binary / command
        path.write_text(source)
        path.chmod(0o755)
    docker = binary / 'docker'
    docker.write_text(f'#!{sys.executable}\n' + r'''
import json,os,sys
from pathlib import Path
a=sys.argv[1:]
with open(os.environ['UPGRADE_TEST_LOG'],'a') as f:f.write(json.dumps(a)+'\n')
if a[0]=='info':
    if '--format' in a:print(os.environ['UPGRADE_TEST_ROOT'])
elif a[0]=='inspect':
    fmt=a[a.index('--format')+1] if '--format' in a else ''
    if 'compose.service' in fmt:print('app' if a[-1]=='old-app' else 'worker')
    elif 'compose.project' in fmt:print('cutting-report')
    elif '.Image' in fmt:print('sha256:old-image')
    elif '.Mounts' in fmt:
        print('cutting-report_postgres_data' if '/var/lib/postgresql' in fmt else 'cutting-report_cutting_reports' if '/app/reports' in fmt else 'cutting-report_cutting_logs' if '/app/logs' in fmt else 'another-volume' if os.environ.get('UPGRADE_TEST_UPDATE_WRONG_VOLUME') else 'cutting-report_cutting_data')
    else:print('[]')
elif a[:2]==['volume','inspect']:
    if a[-1]=='cutting-report_postgres_data':sys.exit(0 if os.environ.get('UPGRADE_TEST_PG_EXISTS') else 1)
elif a[0]=='compose':
    if 'config' in a:
        if '--images' in a:print('cutting-report:local\npostgres:18.6-bookworm')
        elif '--services' in a:
            print('postgres\napp' if os.environ.get('UPGRADE_TEST_OLD_COMBINED') else 'postgres\napp\nscheduler\nworker\nautomation')
        else:
            vols={k:{'name':'cutting-report_'+k} for k in ('cutting_data','cutting_reports','cutting_logs','postgres_data')}
            if os.environ.get('UPGRADE_TEST_WRONG_VOLUME'):vols['cutting_data']['name']='another-empty-volume'
            print(json.dumps({'name':'cutting-report','volumes':vols}))
    elif 'ps' in a and '-q' in a:
        if 'postgres' in a:print('old-postgres')
        elif 'app' in a and len(a)>a.index('ps')+1 and a[-1]=='app':print('old-app')
        elif '--status' not in a or os.environ.get('UPGRADE_TEST_ROLES_RUNNING'):print('old-app\nold-worker')
    elif 'exec' in a and any('pg_dump' in value for value in a):
        if os.environ.get('UPGRADE_TEST_FAIL_PG_BACKUP'):sys.exit(27)
        print('PGDMP-test-archive')
    elif 'up' in a and '--force-recreate' in a and os.environ.get('UPGRADE_TEST_FAIL_HEALTH'):sys.exit(23)
    elif 'run' in a:
        action=next((x for x in ('readiness','schema','migrate','prepare-consumers') if x in a[a.index('python')+1:]),'upgrade')
        if os.environ.get('UPGRADE_TEST_FAIL_ACTION')==action:sys.exit(19)
        print(json.dumps({'result': 'ready' if action=='check' else 'verified','tables':{'fixture':{}}}))
elif a[0]=='run':
    if '--entrypoint' in a:
        sys.exit(1 if os.environ.get('UPGRADE_TEST_IMAGE_MISMATCH') else 0)
    if any('/release:ro' in x for x in a):
        import pathlib
        import dotenv
        from unittest.mock import patch

        def bind_mount(container_path):
            mount = next(arg for arg in a if f':{container_path}:ro' in arg)
            return Path(mount.split(f':{container_path}:ro', 1)[0])

        read_env = dotenv.dotenv_values
        release = bind_mount('/release')
        old_env = bind_mount('/old.env')
        code = compile(sys.stdin.read(), '<package preflight>', 'exec')
        with patch.object(pathlib, 'Path', lambda path: release if path == '/release' else Path(path)), \
             patch.object(dotenv, 'dotenv_values', lambda path: read_env(old_env if path == '/old.env' else path)):
            exec(code, {})
    if any('/backup/app-files.tgz' in x for x in a):
        mount=next(x for x in a if x.endswith(':/backup:z'))
        (Path(mount[:-len(':/backup:z')])/'app-files.tgz').write_bytes(b'archive-stand-in')
    elif 'sh' in a and any('du -sk' in x for x in a):print('1')
''')
    docker.chmod(0o755)

    def run(**changes):
        pg = '\n'.join(f'{key}=test-only' for key in (
            'POSTGRES_HOST','POSTGRES_PORT','POSTGRES_DATABASE','POSTGRES_USER',
            'POSTGRES_PASSWORD','POSTGRES_BOOTSTRAP_PASSWORD','POSTGRES_MIGRATOR_PASSWORD'))+'\n'
        for folder in (new,old):
            (folder/'.env').write_text(pg)
        if changes.get('UPGRADE_TEST_ENV_PASSWORD_CHANGED'):
            (new/'.env').write_text(pg.replace('POSTGRES_PASSWORD=test-only','POSTGRES_PASSWORD=private-new-password'))
        files={p.relative_to(new).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
               for p in new.rglob('*') if p.is_file()}
        (new/'PACKAGE-MANIFEST.json').write_text(json.dumps({'files':files}))
        if changes.get('UPGRADE_TEST_PACKAGE_DRIFT'):
            (new/'compose.yaml').write_text('tampered')
        command=['bash',str(update_script),str(old),str(backups)]
        result = subprocess.run(command,
                                env={**env, **changes}, text=True, capture_output=True)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls
    return run, backups


def actions(calls):
    return [call[call.index('python')+2] for call in calls
            if call[0]=='compose' and 'scripts/manage_postgres.py' in call]


def test_pg_update_checks_current_schema_before_starting_roles(upgrade):
    run, _ = upgrade
    result, calls = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert actions(calls) == ['readiness', 'readiness']
    before_stop, before_start = [i for i, call in enumerate(calls) if 'readiness' in call]
    assert all('app' in calls[i] and 'migrate' not in calls[i] for i in (before_stop, before_start))
    start = next(i for i, call in enumerate(calls) if '--force-recreate' in call)
    postgres = next(i for i, call in enumerate(calls) if 'up' in call and call[-1] == 'postgres')
    assert before_stop < postgres < before_start < start
    assert '--no-recreate' in calls[postgres]
    app_start = calls[start][calls[start].index('up') + 1:]
    assert app_start[-1] == 'app'
    assert {'--no-deps', '--no-build', '--wait'} <= set(app_start)
    assert app_start[app_start.index('--pull') + 1] == 'never'
    assert not any('prepare-consumers' in call for call in calls)


@pytest.mark.parametrize('combined', [False, True])
def test_verified_pg_update_checks_before_stop_and_rechecks_after_backups_without_migrations(upgrade, combined):
    run, backups = upgrade
    result, calls = run(**({'UPGRADE_TEST_OLD_COMBINED': '1'} if combined else {}))
    assert result.returncode == 0, result.stdout + result.stderr
    assert actions(calls) == ['readiness', 'readiness']
    preflight = next(i for i, call in enumerate(calls) if '--entrypoint' in call)
    stop = next(i for i,c in enumerate(calls) if 'stop' in c)
    dump = next(i for i,c in enumerate(calls) if any('pg_dump' in x for x in c))
    archive = next(i for i,c in enumerate(calls) if any('tar -czf' in x for x in c))
    before_stop, before_start = [i for i, call in enumerate(calls) if 'readiness' in call]
    start = next(i for i, call in enumerate(calls) if '--force-recreate' in call)
    assert preflight < before_stop < stop < dump < archive < before_start < start
    assert calls[stop][calls[stop].index('stop') + 1:] == (
        ['app'] if combined else ['app', 'scheduler', 'worker', 'automation']
    )
    saved, = backups.glob('cutting-before-update-*')
    assert (saved/'postgres.dump').read_bytes().startswith(b'PGDMP')
    assert (saved/'app-files.tgz').stat().st_size > 0
    assert not any(c[0]=='load' or 'down' in c or 'prune' in c for c in calls)


@pytest.mark.parametrize('failure', ['UPGRADE_TEST_ENV_PASSWORD_CHANGED', 'UPGRADE_TEST_PACKAGE_DRIFT', 'UPGRADE_TEST_UPDATE_WRONG_VOLUME'])
def test_pg_update_refuses_unsafe_inputs_before_stopping(upgrade, failure):
    run, _ = upgrade
    result, calls = run(**{failure:'1'})
    assert result.returncode != 0
    assert not any('stop' in c for c in calls)
    assert not actions(calls)
    assert 'private-new-password' not in result.stdout + result.stderr


def test_pg_update_rejects_mismatched_application_image_before_stopping(upgrade):
    run, backups = upgrade
    result, calls = run(UPGRADE_TEST_IMAGE_MISMATCH='1')
    assert result.returncode != 0
    preflight = next(call for call in calls if '--entrypoint' in call)
    assert preflight[preflight.index('--entrypoint') + 1:] == [
        '/usr/local/bin/cutting-entrypoint', 'cutting-report:local', 'test', '-r', '/opt/python-project.sha256',
    ]
    assert not any('stop' in call or 'up' in call for call in calls)
    assert not actions(calls)
    assert not list(backups.glob('cutting-before-update-*'))


@pytest.mark.parametrize('failure', ['UPGRADE_TEST_FAIL_PG_BACKUP', 'UPGRADE_TEST_FAIL_ACTION'])
def test_pg_update_failed_backup_or_readiness_does_not_start(upgrade, failure):
    run, _ = upgrade
    result, calls = run(**{failure:'readiness' if failure.endswith('ACTION') else '1'})
    assert result.returncode != 0
    assert not any('--force-recreate' in call for call in calls)
    assert any('stop' in call for call in calls) == (failure == 'UPGRADE_TEST_FAIL_PG_BACKUP')
    assert not any('down' in c or 'prune' in c for c in calls)


def test_pg_update_failed_health_stops_new_roles_and_keeps_backup(upgrade):
    run, backups = upgrade
    result, calls = run(UPGRADE_TEST_FAIL_HEALTH='1')
    assert result.returncode != 0
    assert any('--force-recreate' in c for c in calls)
    stops = [c[c.index('stop') + 1:] for c in calls if 'stop' in c]
    assert stops == [['app', 'scheduler', 'worker', 'automation'], ['app']]
    assert list(backups.glob('cutting-before-update-*/postgres.dump'))

@pytest.mark.parametrize('failing_action', ['', 'build', 'readiness'])
def test_online_update_builds_and_checks_candidate_before_recreation(tmp_path, failing_action):
    root = Path(__file__).resolve().parents[3]
    executable = tmp_path / 'docker'
    calls = tmp_path / 'calls'
    executable.write_text(
        '#!/bin/sh\nprintf "%s\n" "$*" >> "$LOG"\n'
        'case " $* " in *" $FAIL "*) exit 1;; esac\n'
    )
    executable.chmod(0o700)
    result = subprocess.run(['bash', str(root / 'scripts/linux/start_docker.sh')], check=False,
                            env={**os.environ, 'PATH': f'{tmp_path}:{os.environ["PATH"]}', 'LOG': str(calls),
                                 'FAIL': failing_action or 'none'})
    lines = calls.read_text().splitlines()
    assert (result.returncode != 0) == bool(failing_action)
    assert lines[0] == 'compose build app'
    if failing_action == 'build':
        assert len(lines) == 1
    else:
        assert lines[1].endswith('app python scripts/manage_postgres.py readiness')
        assert '--pull never' in lines[1]
        assert len(lines) == (2 if failing_action else 3)
        if not failing_action:
            assert ' --no-build --pull never ' in lines[2] and lines[2].endswith(' app')
