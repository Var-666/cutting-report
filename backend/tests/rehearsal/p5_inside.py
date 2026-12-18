"""Run only inside the dedicated, isolated P5 container prepared by p5_release.py."""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import mysql.connector
import psycopg

BASE = Path('/tmp/cutting-p5')
OLD, NEW, PRIVATE = (BASE / key for key in ('old', 'new', 'private'))
RESTORED_OLD = BASE / 'restored-old'
P5 = BASE / 'p5'
VOLUMES = ('data', 'reports', 'logs')
PYTHON = sys.executable
DB = {'fresh': 'p5_fresh', 'upgrade': 'p5_upgrade', 'rollback': 'p5_upgrade', 'restored': 'p5_restore',
      'restored-before': 'p5_restore_before'}


class RehearsalError(Exception):
    """A predefined safe failure label."""


def need(condition, message):
    if not condition:
        raise RehearsalError(message)


def private(path, value):
    with path.open('x', encoding='utf-8') as stream:
        stream.write(value)


def cli(root, env, *args):
    result = subprocess.run([PYTHON, str(root / 'scripts/manage_postgres.py'), *map(str, args)], cwd=root,
                            env=env, capture_output=True, timeout=120)
    need(result.returncode == 0, 'maintenance failed: ' + args[0])
    return json.loads(result.stdout)


def environment(root, db, user):
    env = {k: os.environ[k] for k in ('PATH', 'LANG', 'HOME', 'PLAYWRIGHT_BROWSERS_PATH') if k in os.environ}
    return dict(env, PYTHONPATH=str(root / 'backend'), PYTHONDONTWRITEBYTECODE='1', APP_ENV='production',
                AUTH_COOKIE_SECURE='false', POSTGRES_HOST='p5-pg', POSTGRES_PORT='5432', POSTGRES_DATABASE=db,
                POSTGRES_USER=user, POSTGRES_PASSWORD=secrets[user])


def api(client, path, data=None, method=None):
    request = Request('http://127.0.0.1:8000/api/v1/' + path,
                      data=None if data is None else json.dumps(data).encode(), method=method,
                      headers={'Content-Type': 'application/json'})
    with client.open(request, timeout=6) as response:
        return json.load(response)


def wait(check, label, proc=None):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        if proc:
            need(proc.poll() is None, 'supervisor exited: ' + label)
        try:
            value = check()
            if value:
                return value
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(.4)
    raise RehearsalError('readiness timeout: ' + label)


@contextmanager
def running(root, db, *, launch=False):
    env = environment(root, db, 'cutting_app')
    args = ([str(NEW / 'scripts/legacy_configuration_capture.py'), '--launch-with-evidence', str(PRIVATE / 'startup')]
            if launch else ['-m', 'app.docker_runtime'])
    err = tempfile.TemporaryFile(dir=PRIVATE)
    proc = subprocess.Popen([PYTHON, *args], cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=err)
    completed = False
    try:
        client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        wait(lambda: api(client, 'health')['data']['background_ready'], 'four roles', proc)
        children = Path(f'/proc/{proc.pid}/task/{proc.pid}/children').read_text().split()
        commands = [(Path('/proc') / pid / 'cmdline').read_bytes().split(b'\0') for pid in children]
        modules = {part for cmd in commands for part in cmd if part in
                   (b'uvicorn', b'app.worker', b'app.scheduler', b'app.automation_worker')}
        expected = {b'uvicorn', b'app.worker'} if root == NEW else {
            b'uvicorn', b'app.worker', b'app.scheduler', b'app.automation_worker'}
        need(modules == expected and len(commands) == len(expected), 'unexpected business process topology')
        yield client, proc.pid
        completed = True
    except RehearsalError:
        if proc.poll() is not None:
            err.seek(0)
            log = err.read().decode(errors='replace')
            for file in sorted((root / 'logs/operations').glob('*.jsonl')):
                for line in file.read_bytes().splitlines():
                    item = json.loads(line)
                    if item.get('error_code') == 'PROCESS_EXIT':
                        for frame in reversed(item.get('exception', {}).get('frames', [])):
                            if re.fullmatch(r'[a-z_]{1,52}\.py', frame['file']) and type(frame['line']) is int:
                                raise RehearsalError(f"startup frame {frame['file']}:{frame['line']}") from None
            frames = re.findall(r'File "([^"]+)", line ([0-9]+), in ', log)
            if frames:
                file, number = frames[-1]
                # Print only the basename and line number for a frame from known code.
                path = Path(file)
                if path.is_relative_to(root / 'backend/app') or path == NEW / 'scripts/legacy_configuration_capture.py':
                    raise RehearsalError('startup frame ' + path.name + ':' + number) from None
            for category in ('不支持的旧版监督进程', '无法核验', 'PermissionError', 'ModuleNotFoundError',
                             'ValueError', 'FileNotFoundError', 'OperationalError'):
                if category in log:
                    raise RehearsalError('startup category ' + category) from None
        raise
    finally:
        err.close()
        proc.terminate()
        try:
            proc.wait(timeout=45)
            if completed:
                need(proc.returncode == 0, 'supervisor did not drain')
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise RehearsalError('supervisor did not drain') from None


def login(client, *, bootstrap=False):
    data = {'username': 'p5-admin', 'password': secrets['admin']}
    if bootstrap:
        data['display_name'] = 'P5 fixture'
    api(client, 'auth/bootstrap' if bootstrap else 'auth/login', data)


def write_business(client, mark):
    api(client, 'auth/users', {'username': 'p5-' + mark, 'password': secrets['user'], 'display_name': mark, 'role': 'worker'})
    saved = api(client, 'automation/schedules', {'device_id': 'Cutter01', 'name': 'p5-' + mark, 'report_type': 'workshop',
                'recipients': ['fixture@example.invalid']})['data']
    api(client, 'automation/schedules/' + saved['schedule_id'], {'enabled': False}, 'PATCH')


def check_records(client, *, before_only=False):
    users = {v['username'] for v in api(client, 'auth/users')['data']['items']}
    schedules = {v['name']: v['enabled'] for v in api(client, 'automation/schedules')['data']['items']}
    if before_only:
        need('p5-after' not in users and 'p5-after' not in schedules, 'unexpected later business records')
    for mark in (('p5-before',) if before_only else ('p5-before', 'p5-after')):
        need(mark in users and schedules.get(mark) is False, 'compatible history mismatch')


def cache(client, seconds):
    api(client, 'database/report-cache', dict(current_seconds=seconds, history_seconds=661, query_seconds=131,
                                              refresh_seconds=37), 'PUT')


def read_cache(client):
    return api(client, 'database/report-cache')['data']['current_seconds']


def db_check(db, query, user='cutting_app'):
    with psycopg.connect(host='p5-pg', dbname=db, user=user, password=secrets[user]) as conn:
        return conn.execute(query).fetchone()


def check_weld(entries):
    entry, = [source for source in entries if source['id'] == 'welding-production']
    need((entry['host'], entry['port'], entry['database'], entry['username'], entry['enabled']) ==
         ('p5-mysql', 3306, 'p5_weld', 'p5_reader', False), 'isolated MySQL binding mismatch')
    with mysql.connector.connect(host='p5-mysql', database='p5_weld', user='p5_reader',
                                 password=entry['password']) as connection:
        cursor = connection.cursor()
        cursor.execute('SELECT 1')
        need(cursor.fetchone() == (1,), 'saved MySQL credential rejected')
        cursor.close()


def check_saved_weld(db):
    entries, = db_check(db, "SELECT configuration->'database_sources' FROM app_state.business_configuration")
    check_weld(entries)


def prepare(db, fresh, root=OLD):
    app = environment(root, db, 'cutting_app')
    if not (root / '.env').exists():
        # Ship only public v2 template objects, never a developer's .env or private material.
        from dotenv import dotenv_values
        sample = dotenv_values(root / '.env.example', interpolate=False)
        entries = json.loads(sample['DATABASE_SOURCES_JSON'])
        for entry in entries:
            if entry['engine'] == 'mysql':
                entry.update(host='p5-mysql', port=3306, database='p5_weld', username='p5_reader',
                             password=secrets['weld'], enabled=False)
        private(root / '.env', "APP_DATA_SOURCE_MODE=demo\nPRODUCTION_LINES_JSON='" + sample['PRODUCTION_LINES_JSON']
                + "'\nDATABASE_SOURCES_JSON='" + json.dumps(entries) + "'\n")
    if fresh:
        from app.configuration.legacy import load_settings
        from app.models.business_configuration import BusinessConfiguration
        target = BusinessConfiguration.from_settings(load_settings(root, app))
        private(PRIVATE / 'manifest', json.dumps(target.to_storage()))
        private(PRIVATE / 'app-password', secrets['cutting_app'])


def ready(db, revision):
    result = cli(NEW, environment(NEW, db, 'cutting_app'), 'readiness')
    need(result == {'schema': '018_remove_system_operations', 'revision': revision},
         'ordinary readiness did not verify expected schema and revision')


def file_snapshot(root):
    result = {}
    for name in VOLUMES:
        directory = root / name
        for path in (directory, *directory.rglob('*')):
            info = path.lstat()
            need(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), 'unexpected archive entry type')
            digest = hashlib.sha256(path.read_bytes()).digest() if path.is_file() else None
            result[path.relative_to(root)] = (info.st_mode, info.st_uid, info.st_gid, digest)
    return result


def restored_before(db):
    need(os.geteuid() != 0 and not (RESTORED_OLD / '.env').exists(), 'invalid restore target')
    need(file_snapshot(RESTORED_OLD) == file_snapshot(OLD), 'restored volume content or metadata mismatch')
    for name in VOLUMES:
        entry = RESTORED_OLD / name / 'p5-private-fixture'
        need(entry.stat().st_uid == os.geteuid() and stat.S_IMODE(entry.stat().st_mode) == 0o600
             and entry.read_text() == name + ':before', 'private fixture not restored')
    # The deployment environment is provisioned independently; it is not part of app-files.tgz.
    prepare(db, False, RESTORED_OLD)
    rows = cli(RESTORED_OLD, environment(RESTORED_OLD, db, 'cutting_app'), 'status')['postgres_versions']
    need(len(rows) == 16 and rows[-1]['version'] == '016_automation_report_window', 'old schema is not exact 016')
    with running(RESTORED_OLD, db) as (client, _):
        login(client)
        check_records(client, before_only=True)
        need(read_cache(client) == 203, 'pre-upgrade saved config mismatch')


def exercise(phase):
    db = DB[phase]
    oldmaint, maint = [environment(root, db, 'cutting_migrator') for root in (OLD, NEW)]
    archive = PRIVATE / 'capture'
    if phase == 'fresh':
        prepare(db, True)
        cli(NEW, maint, 'schema', '--include-business-configuration', '--confirm-stopped')
        cli(NEW, maint, 'config-init', '--configuration', PRIVATE / 'manifest', '--app-password-file',
            PRIVATE / 'app-password', '--demo')
        ready(db, 1)
        with running(NEW, db) as (client, _):
            login(client, bootstrap=True)
        return
    if phase == 'upgrade':
        prepare(db, False)
        cli(OLD, oldmaint, 'schema')
        with running(OLD, db, launch=True) as (client, pid):
            login(client, bootstrap=True)
            write_business(client, 'before')
            cache(client, 203)
            def consistent():
                # Only the pre-migration 016 server exposes this capture endpoint.
                report = api(client, 'configuration/diagnostics')
                return report if report['data']['consistent'] and not report['data']['errors'] else None
            report = wait(consistent, 'legacy diagnostics')
            private(PRIVATE / 'diagnostics', json.dumps(report))
            cli(NEW, maint, 'config-capture', '--supervisor-pid', str(pid), '--startup-evidence', PRIVATE / 'startup',
                '--diagnostics', PRIVATE / 'diagnostics', '--output', archive)
            cli(NEW, maint, 'config-precheck', '--legacy-capture', archive)
        for name in VOLUMES:
            private(OLD / name / 'p5-private-fixture', name + ':before')
        return
    if phase == 'restored-before':
        restored_before(db)
        return
    if phase == 'restored':
        ready(db, 3)
        check_saved_weld(db)
        with running(NEW, db) as (client, _):
            login(client)
            check_records(client)
            need(read_cache(client) == 307, 'restored saved config mismatch')
        return
    cli(NEW, maint, 'config-rollback', '--legacy-capture', archive, '--output', PRIVATE / 'export')
    cli(NEW, maint, 'config-rollback', '--legacy-capture', archive, '--output', PRIVATE / 'rollback',
        '--rollback-schema', '--confirm-stopped')
    need(not (PRIVATE / 'rollback/.env').exists(), 'unexpected root file in export')
    # The documented operator file replacement happens ONLY after the exact schema rollback succeeds.
    shutil.copyfile(PRIVATE / 'rollback/data/settings.env', OLD / 'data/settings.env')
    rows = cli(OLD, oldmaint, 'status')['postgres_versions']
    need(len(rows) == 16, 'old schema is not exact 016')
    loaded = subprocess.run([PYTHON, '-c', 'import json,os; from pathlib import Path; '
                            'from app.configuration_loader import load_settings; '
                            'print(load_settings(Path.cwd(), os.environ).database_sources_json)'],
                            cwd=OLD, env=environment(OLD, db, 'cutting_app'), capture_output=True, timeout=20)
    need(loaded.returncode == 0, 'old saved source loader failed')
    check_weld(json.loads(loaded.stdout))
    with running(OLD, db) as (client, _):
        login(client)
        check_records(client)
        need(read_cache(client) == 307, 'rolled-back saved config mismatch')


def wait_for_configuration(db):
    def observed():
        return db_check(db, """
            SELECT count(*) = 4 FROM app_state.process_leases
            WHERE name IN ('web', 'worker:consumer', 'scheduler', 'automation')
              AND expires_at > EXTRACT(EPOCH FROM statement_timestamp())
              AND COALESCE(status_json::jsonb->>'draining', 'false') = 'false'
              AND COALESCE(status_json::jsonb->'stalled_workers', '[]'::jsonb) = '[]'::jsonb
              AND status_json::jsonb->'configuration' @> '{"load_state":"healthy","processed_revision":3}'
        """) == (True,)
    wait(observed, 'worker config revision')


def cutover():
    db = DB['upgrade']
    maint = environment(NEW, db, 'cutting_migrator')
    cli(NEW, maint, 'schema', '--include-business-configuration', '--confirm-stopped')
    cli(NEW, maint, 'config-migrate', '--legacy-capture', PRIVATE / 'capture')
    ready(db, 1)
    with running(NEW, db) as (client, _):
        login(client)
        need(read_cache(client) == 203, 'migration lost saved config')
        write_business(client, 'after')
        cache(client, 301)
        cache(client, 307)
        wait_for_configuration(db)
    ready(db, 3)
    row = db_check(db, 'SELECT revision, verified_at IS NOT NULL FROM app_state.business_configuration')
    need(row == (3, True), 'expected latest verified third revision')
    check_saved_weld(db)


def expect_stopped(db):
    row = db_check(db, '''
        SELECT NOT EXISTS (SELECT 1 FROM pg_stat_activity
            WHERE datname=current_database() AND usename='cutting_app' AND pid<>pg_backend_pid())
           AND NOT EXISTS (SELECT 1 FROM app_state.process_leases
            WHERE expires_at>EXTRACT(EPOCH FROM clock_timestamp()))
    ''', user='cutting_migrator')
    need(row == (True,), 'previous application sessions or leases are still live')


COMPLETED_TASKS = """SELECT task_id, status, attempts FROM app_state.background_tasks
                     WHERE kind='database_monitor' AND status='completed' ORDER BY created_at"""


def p5_before():
    # Use the historical binary to produce its own 017 configuration, before 018 deletes data.
    db = 'p5_previous'
    maint = environment(P5, db, 'cutting_migrator')
    manifest = subprocess.run([PYTHON, '-c',
        'import json,os,sys; from pathlib import Path; from app.configuration_loader import load_settings; '
        'from app.models.business_configuration import BusinessConfiguration; '
        'print(json.dumps(BusinessConfiguration.from_settings(load_settings(Path(sys.argv[1]), os.environ)).to_storage()))',
        str(OLD)], cwd=P5, env=environment(P5, db, 'cutting_app'), capture_output=True, timeout=20)
    need(manifest.returncode == 0, 'old saved source loader failed')
    private(PRIVATE / 'previous-manifest', manifest.stdout.decode())
    cli(P5, maint, 'schema', '--include-business-configuration', '--confirm-stopped')
    cli(P5, maint, 'config-init', '--configuration', PRIVATE / 'previous-manifest', '--app-password-file',
        PRIVATE / 'app-password', '--demo')
    with running(P5, db) as (client, _):
        login(client, bootstrap=True)
        write_business(client, 'before')
        cache(client, 203)
        private(P5 / 'reports/p6-shared-fixture', 'before')
        wait(lambda: db_check(db, COMPLETED_TASKS), 'P5 completed task')
    expect_stopped(db)
    need(cli(P5, environment(P5, db, 'cutting_app'), 'readiness') ==
         {'schema': '017_business_configuration', 'revision': 2}, 'P5/P6 exact 017 readiness mismatch')


def p6_roundtrip():
    # Migrate a restored copy and keep the matched 017 database and files for rollback.
    db = 'p5_cutover'
    for directory in VOLUMES:
        if (NEW / directory).exists():
            (NEW / directory).rename(PRIVATE / ('previous-run-' + directory))
        shutil.copytree(P5 / directory, NEW / directory)
    marker = NEW / 'reports/p6-shared-fixture'
    historical = db_check('p5_previous', COMPLETED_TASKS)
    expect_stopped(db)
    cli(NEW, environment(NEW, db, 'cutting_migrator'), 'schema', '--include-business-configuration', '--confirm-stopped')
    ready(db, 2)
    with running(NEW, db) as (client, _):
        login(client)
        check_records(client, before_only=True)
        need(db_check(db, COMPLETED_TASKS) == historical, 'completed task history mismatch')
        need(read_cache(client) == 203, 'migration lost saved config')
        write_business(client, 'after')
        cache(client, 307)
        wait_for_configuration(db)
        need(marker.read_text() == 'before', 'cutover business file mismatch')
        private(NEW / 'data/p6-latest', 'after')
    expect_stopped(db)
    ready(db, 3)
    with running(NEW, db) as (client, _):
        login(client)
        check_records(client)
        need(db_check(db, COMPLETED_TASKS) == historical, 'completed task history mismatch')
        need(read_cache(client) == 307, 'rolled-back saved config mismatch')
        need((NEW / 'data/p6-latest').read_text() == 'after', 'cutover business file mismatch')
    expect_stopped(db)
    with running(P5, 'p5_previous') as (client, _):
        login(client)
        check_records(client, before_only=True)
        need(read_cache(client) == 203, 'pre-upgrade saved config mismatch')
        need((P5 / 'reports/p6-shared-fixture').read_text() == 'before' and not (P5 / 'data/p6-latest').exists(),
             'cutover business file mismatch')
    expect_stopped('p5_previous')


if __name__ == '__main__':
    os.umask(0o077)
    phase, = sys.argv[1:]
    try:
        need(BASE.is_dir() and (BASE / 'private/credentials').is_file(), 'missing private rehearsal context')
        secrets = json.loads((PRIVATE / 'credentials').read_text())
        if phase == 'cutover':
            cutover()
        elif phase == 'p5-before':
            p5_before()
        elif phase == 'p6-roundtrip':
            p6_roundtrip()
        else:
            exercise(phase)
    except Exception as exc:
        # No driver text, HTTP payload, configuration value or private path in ordinary output.
        message = str(exc) if type(exc) is RehearsalError else type(exc).__name__
        print(f'{phase}: {message}', file=sys.stderr)
        sys.exit(1)
    print(f'{phase}: passed')
