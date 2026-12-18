"""Disposable P5 release rehearsal; --snapshot is an isolated reviewed release tree.

--manifest is a reviewed JSON mapping of runtime-relative paths to SHA256, including
the test driver. No copying of the checkout, real .env, volumes or network ports.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import tarfile
import time
from uuid import uuid4

REF = '1260646f885984deecee092247a67fae8482b580'
P5_REF = 'cbc8e0363666fe327bbce9eb155fd83bf78e1324'
BASE = '/tmp/cutting-p5'
LOCK = ('backend/pyproject.toml', 'backend/uv.lock', 'backend/.python-version')
FIXED = {*LOCK, '.env.example', 'scripts/manage_postgres.py', 'scripts/configuration_maintenance.py',
         'scripts/legacy_configuration_capture.py', 'scripts/postgres/grant_runtime.sql',
         'scripts/postgres/10-roles.sql', 'backend/tests/rehearsal/p5_inside.py'}
# Only these known strings may leave the isolated process on failure.
SAFE = {'unexpected later business records', 'unexpected archive entry type', 'invalid restore target',
        'restored volume content or metadata mismatch', 'private fixture not restored', 'pre-upgrade saved config mismatch','supervisor exited: four roles', 'readiness timeout: four roles', 'readiness timeout: legacy diagnostics',
        'unexpected business process topology', 'previous application sessions or leases are still live',
        'cutover business file mismatch', 'P5/P6 exact 017 readiness mismatch',
        'readiness timeout: worker config revision', 'supervisor exited: worker config revision',
        'readiness timeout: P5 completed task', 'completed task history mismatch',
        'supervisor did not drain', 'compatible history mismatch', 'isolated MySQL binding mismatch',
        'saved MySQL credential rejected', 'ordinary readiness did not verify expected schema and revision',
        'restored saved config mismatch', 'unexpected root file in export', 'old schema is not exact 016',
        'old saved source loader failed', 'rolled-back saved config mismatch', 'migration lost saved config',
        'expected latest verified third revision', 'missing private rehearsal context',
        'HTTPError', 'KeyError', 'ValueError', 'TypeError', 'TimeoutExpired', 'OperationalError',
        'ProgrammingError', 'FileNotFoundError', 'PermissionError', 'ModuleNotFoundError',
        *('maintenance failed: ' + cmd for cmd in ('schema', 'config-init', 'config-capture', 'config-precheck',
                                                   'config-migrate', 'config-rollback', 'readiness', 'status'))}
DOCKER = ['/usr/local/bin/docker', '--context', 'desktop-linux']


class RehearsalError(Exception):
    """Only predetermined stage labels; never include private command output."""


def run(argv, *, input=None, env=None, timeout=240):
    return subprocess.run(argv, input=input, capture_output=True, env=env, timeout=timeout)


def checked(argv, label, **kwargs):
    result = run(argv, **kwargs)
    if result.returncode:
        raise RehearsalError(label)
    return result.stdout


def trusted_name(name):
    p = Path(name)
    return (not p.is_absolute() and p.as_posix() == name and '..' not in p.parts and
            (name in FIXED or (name.startswith('backend/app/') and p.suffix in {'.py', '.sql', '.cnf', '.j2', '.json'})))


def sealed(tree, manifest):
    entries = json.loads(manifest.read_bytes())
    if not isinstance(entries, dict) or not FIXED <= entries.keys():
        raise RehearsalError('incomplete reviewed manifest')
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode='w:gz') as tar:
        for name, digest in sorted(entries.items()):
            path = tree / name
            if not trusted_name(name) or not path.is_file() or path.resolve() != path:
                raise RehearsalError('invalid reviewed manifest path')
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise RehearsalError('reviewed snapshot changed')
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(data), 0o600
            tar.addfile(item, io.BytesIO(data))
    return content.getvalue()


class Lab:
    def __init__(self):
        self.tag = 'p5-' + uuid4().hex
        self.label = 'org.cutting.p5=' + self.tag
        self.network = self.tag + '-net'
        self.created = []

    def docker(self, *args, stage=None, **kwargs):
        return checked([*DOCKER, *args], stage or ('docker ' + args[0] + ' failed'), **kwargs)

    def boot(self, key, image, env, *cmd):
        identity = self.docker('image', 'inspect', '--format', '{{.Id}}', image).decode().strip()
        name = self.tag + '-' + key
        self.docker('run', '--detach', '--pull=never', '--label', self.label, '--network', self.network,
                    '--network-alias', 'p5-' + key, '--name', name,
                    *(arg for k in env for arg in ('--env', k)),
                    *(('--entrypoint', 'sleep') if key == 'app' else ()), identity, *cmd,
                    env={**os.environ, **env})
        self.created.append(('container', name))
        return name

    def close(self):
        errors = []
        for kind, name in reversed(self.created):
            flag = '{{index .Config.Labels "org.cutting.p5"}}' if kind == 'container' else '{{index .Labels "org.cutting.p5"}}'
            try:
                if self.docker(kind, 'inspect', '--format', flag, name).decode().strip() != self.tag:
                    raise RehearsalError('cleanup ownership mismatch')
                self.docker(kind, 'rm', *(('--force', '--volumes') if kind == 'container' else ()), name)
            except RehearsalError:
                errors.append(name)
        if errors:
            raise RehearsalError('cleanup required: ' + ', '.join(errors))


def rehearse(args):
    snapshot = args.snapshot.resolve(strict=True)
    new = sealed(snapshot, args.manifest)
    old = checked(['git', '-C', str(args.repository), 'archive', REF, '--', 'backend/app', *LOCK, '.env.example',
                   'scripts/manage_postgres.py', 'scripts/postgres'], 'immutable baseline missing')
    previous = checked(['git', '-C', str(args.repository), 'archive', P5_REF, '--', 'backend/app', *LOCK,
                        'scripts/manage_postgres.py', 'scripts/configuration_maintenance.py',
                        'scripts/legacy_configuration_capture.py', 'scripts/postgres/grant_runtime.sql'],
                       'immutable P5 baseline missing')
    lab = Lab()
    docker = lab.docker
    endpoint = docker('context', 'inspect', 'desktop-linux', '--format', '{{.Endpoints.docker.Host}}').decode().strip()
    if not endpoint.startswith('unix:///') or docker('info', '--format', '{{.OSType}}').strip() != b'linux':
        raise RehearsalError('requires local desktop-linux socket')
    passwords = {k: secrets.token_hex(24) for k in ('cutting_app', 'cutting_migrator', 'bootstrap', 'root', 'weld', 'admin', 'user')}
    try:
        docker('network', 'create', '--internal', '--label', lab.label, lab.network)
        lab.created.append(('network', lab.network))
        pg = lab.boot('pg', 'postgres:18.6-bookworm', {'POSTGRES_PASSWORD': passwords['bootstrap'],
                      'POSTGRES_APP_PASSWORD': passwords['cutting_app'], 'POSTGRES_MIGRATOR_PASSWORD': passwords['cutting_migrator']})
        mysql = lab.boot('mysql', 'mysql:8.4', {'MYSQL_ROOT_PASSWORD': passwords['root'], 'MYSQL_USER': 'p5_reader',
                         'MYSQL_PASSWORD': passwords['weld'], 'MYSQL_DATABASE': 'p5_weld'})
        app = lab.boot('app', args.image, {}, 'infinity')
        for container, cmd in ((pg, ['pg_isready', '-h', '127.0.0.1', '-U', 'postgres']),
                               (mysql, ['sh', '-ec', 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -h127.0.0.1 -u"$MYSQL_USER" "$MYSQL_DATABASE" -e "SELECT 1"'])):
            for _ in range(120):
                if not run([*DOCKER, 'exec', container, *cmd]).returncode:
                    break
                time.sleep(1)
            else:
                raise RehearsalError('database startup timed out')
        def sql(db, data):
            docker('exec', '-i', pg, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db, input=data, stage="bootstrap: provision isolated roles")
        with tarfile.open(fileobj=io.BytesIO(new), mode='r:gz') as tar:
            sql('postgres', tar.extractfile('scripts/postgres/10-roles.sql').read())
        for name in ('p5_fresh', 'p5_upgrade', 'p5_restore', 'p5_restore_before', 'p5_previous', 'p5_cutover'):
            docker('exec', pg, 'createdb', '-U', 'postgres', '-O', 'cutting_migrator',
                   *(('-T', 'postgres') if name in ('p5_fresh', 'p5_upgrade', 'p5_previous') else ()), name, stage='bootstrap: create ' + name)
        for name, content in (('old', old), ('new', new), ('restored-old', old), ('p5', previous)):
            root = BASE + '/' + name
            docker('exec', app, 'mkdir', '-m', '700', '-p', root, stage=name + ': create staging directory')
            docker('exec', '-i', app, 'tar', '-xzf' if name == 'new' else '-xf', '-', '-C', root, input=content, stage=name + ': extract reviewed archive')
            docker('exec', '-w', root, app, 'sh', '-ec',
                   "sed 's|/app/backend/|backend/|' /opt/python-project.sha256 | sha256sum -c --status", stage=name + ': verify interpreter dependency receipt')
        docker('exec', app, 'mkdir', '-m', '700', BASE + '/private', stage='bootstrap: create private directory')
        docker('exec', '-i', app, 'sh', '-ec', 'umask 077; cat > ' + BASE + '/private/credentials',
               input=json.dumps(passwords).encode(), stage='bootstrap: write synthetic credentials')
        def phase(name):
            result = run([*DOCKER, 'exec', '-e', 'PYTHONPATH=' + BASE + '/new/backend', app, 'python',
                          BASE + '/new/backend/tests/rehearsal/p5_inside.py', name], timeout=600)
            if result.returncode:
                last = result.stderr.rstrip().split(b'\n')[-1]
                prefix = (name + ': ').encode()
                label = last[len(prefix):].decode('ascii', 'replace') if last.startswith(prefix) else ''
                raise RehearsalError(name + ': ' + (label if (label in SAFE or re.fullmatch(r'startup frame [a-z_]{1,52}\.py:[0-9]{1,5}', label) or label in {'startup category ' + c for c in ('PermissionError','ModuleNotFoundError','ValueError','FileNotFoundError','OperationalError')}) else 'isolated step failed'))
            print(name + ': passed', flush=True)
        def dump(label, db='p5_upgrade'):
            dest = '/tmp/' + label + '.dump'
            docker('exec', pg, 'sh', '-ec', 'umask 077; pg_dump -Fc -U postgres -f "$1" "$2"', 'dump', dest, db, stage=label + ': dump')
            docker('exec', pg, 'pg_restore', '-l', dest, stage=label + ': read dump catalog')
            return dest
        phase('fresh')
        phase('upgrade')
        before = dump('before')
        archive = BASE + '/private/app-files.tgz'
        docker('exec', '--user', '0:0', app, 'sh', '-ec',
               'umask 077; tar -czf "$1" -C "$2" data reports logs', 'tar', archive, BASE + '/old',
               stage='before: archive app files')
        phase('cutover')
        docker('exec', pg, 'pg_restore', '--exit-on-error', '--single-transaction', '-U', 'postgres',
               '-d', 'p5_restore_before', before, stage='before: restore independent database')
        docker('exec', '--user', '0:0', app, 'tar', '--numeric-owner', '-xzpf', archive, '-C', BASE + '/restored-old',
               stage='before: restore independent app files')
        phase('restored-before')
        after = dump('after')
        docker('exec', pg, 'pg_restore', '--exit-on-error', '--single-transaction', '-U', 'postgres', '-d', 'p5_restore', after, stage='after: restore independent database')
        phase('restored')
        print('after: independently restored database verified', flush=True)
        phase('rollback')
        phase('p5-before')
        previous_dump = dump('previous', 'p5_previous')
        docker('exec', pg, 'pg_restore', '--exit-on-error', '--single-transaction', '-U', 'postgres',
               '-d', 'p5_cutover', previous_dump, stage='restore exact 017 for upgrade')
        phase('p6-roundtrip')
    finally:
        lab.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('repository', 'snapshot', 'manifest'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--image', default='cutting-report:runtime-20261123-v1')
    try:
        rehearse(parser.parse_args())
    except (RehearsalError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc) if isinstance(exc, RehearsalError) else type(exc).__name__) from None
