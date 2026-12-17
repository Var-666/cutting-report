"""Synthetic P2 evidence: never read this checkout's .env or another process environment."""
import json
import runpy

import pytest

from scripts import legacy_configuration_capture as capture
from tests.line_fixtures import configuration
from tests.legacy_capture_fixtures import install_p2_sources


def report():
    version = {'state': 'running', 'available': True, 'loaded_at': '2026-01-01T00:00:00+00:00'}
    okay = {'status': 'effective', 'matches_saved': True}
    return {'success': True, 'data': {'consistent': True, 'errors': [],
            'processes': {**dict.fromkeys(capture.ROLES, version), 'consumers': {'unit': version}},
            'items': [{'key': k, 'valid': True, 'process_mismatch': False, 'restart_required': False,
                       'status': 'effective', 'processes': {**dict.fromkeys(capture.ROLES, okay),
                                                            'consumers': {'unit': okay}}}
                      for k in sorted(capture.KEYS)]}}


@pytest.mark.parametrize('case', ['okay', 'pending', 'missing_role', 'missing_field', 'restart', 'consumer'])
def test_admin_diagnostic_gates_every_role_field_and_consumer(case):
    exported = report()
    values = exported['data']
    row = values['items'][0]
    if case == 'okay':
        capture.check_report(exported)
        return
    if case == 'pending':
        row['processes']['scheduler'] = {'status': 'pending', 'matches_saved': True}
    elif case == 'missing_role':
        values['processes']['automation'] = {'available': False}
    elif case == 'missing_field':
        values['items'].pop()
    elif case == 'restart':
        row['restart_required'] = True
    else:
        row['processes']['consumers'] = {}
    with pytest.raises(capture.LegacyCaptureError):
        capture.check_report(exported)


def bundle(tmp_path, monkeypatch):
    proc = tmp_path / 'proc'
    marker = proc / 'sys/kernel/random/boot_id'
    marker.parent.mkdir(parents=True)
    marker.write_text('test-boot-id')
    monkeypatch.setattr(capture, 'PROC', proc)  # simulated external Linux procfs on macOS too
    root = tmp_path / 'deployment'
    (root / 'data').mkdir(parents=True)
    cfg = configuration(root)
    app = root/'backend/app'
    app.mkdir(parents=True)
    install_p2_sources(app, capture.P2)
    files = {'.env': 'LLM_MODEL=base\n', 'data/settings.env': 'LLM_MODEL=saved\nLLM_ENABLED=false\n'}
    for name, content in files.items():
        (root / name).write_text(content)
    doc = {'version': 1, 'boot': marker.read_text(), 'group': {
        r: [i, 1000 + i] for i, r in enumerate(sorted(capture.ROLES | {'supervisor'}), 10)},
        'root': str(root), 'root_id': [root.stat().st_dev, root.stat().st_ino], 'docker': None,
        'environment': {'LLM_MODEL': 'process', 'LLM_API_KEY': 'synthetic-private', 'APP_DATA_SOURCE_MODE': 'demo',
                        'PRODUCTION_LINES_JSON': cfg.production_lines_json, 'DATABASE_SOURCES_JSON': cfg.database_sources_json},
        'files': files, 'code': capture.code_identity(root/'backend')}
    path = tmp_path / 'private.json'
    path.write_text(json.dumps(doc))
    path.chmod(0o600)
    return path, doc, proc, root


def test_private_replay_real_p2_precedence_and_stop_gate(tmp_path, monkeypatch):
    path, doc, proc, root = bundle(tmp_path, monkeypatch)
    old = capture.read_capture(path)
    assert old.configuration.llm_model == 'saved' and old.configuration.llm_enabled is False
    assert old.configuration.llm_api_key.get_secret_value() == 'synthetic-private'
    assert old.sources['LLM_MODEL'] == 'data/settings.env'
    assert 'synthetic-private' not in repr(old)
    old.assert_stopped()
    (root/'data/settings.env').write_text('LLM_MODEL=other\n')
    with pytest.raises(capture.LegacyCaptureError):
        old.assert_stopped()
    (root/'data/settings.env').write_text(doc['files']['data/settings.env'])
    pid, ticks = doc['group']['web']
    entry = proc / str(pid)
    entry.mkdir()
    (entry/'stat').write_text(f'{pid} (test) S ' + '0 ' * 18 + str(ticks))
    with pytest.raises(capture.LegacyCaptureError):
        old.assert_stopped()


@pytest.mark.parametrize('case', ['extra_env', 'interpolation', 'host', 'permissions', 'symlink'])
def test_unprovable_or_unsafe_evidence_fails_without_values(tmp_path, monkeypatch, case):
    path, doc, _, _ = bundle(tmp_path, monkeypatch)
    if case == 'extra_env':
        doc['environment']['UNKNOWN_ENV'] = 'synthetic-private'
    elif case == 'interpolation':
        doc['files']['.env'] = 'LLM_MODEL=${UNDECLARED}'
    elif case == 'host':
        doc['boot'] = 'another-host'
    elif case == 'permissions':
        path.chmod(0o644)
    path.write_text(json.dumps(doc))
    if case == 'symlink':
        link = tmp_path / 'link'
        link.symlink_to(path)
        path = link
    with pytest.raises(capture.LegacyCaptureError) as exc:
        capture.read_capture(path)
    assert 'synthetic-private' not in str(exc.value)


def test_capture_binds_startup_and_diagnostics_to_supervised_deployment(tmp_path, monkeypatch):
    import time
    from datetime import datetime, timezone

    from app.services.configuration_diagnostics import safe_value, source_label

    bundle_path, doc, proc, root = bundle(tmp_path, monkeypatch)
    supervisor, _ = doc['group']['supervisor']
    role_commands = runpy.run_path(str(root / 'backend/app/docker_runtime.py'))['role_commands']
    commands = {**role_commands('127.0.0.1'), 'supervisor': ('python', '-m', 'app.docker_runtime')}
    btime = int(time.time()) - 1000
    (proc/'stat').write_text(f'btime {btime}\n')
    for role, (pid, ticks) in doc['group'].items():
        entry = proc/str(pid)
        entry.mkdir()
        (entry/'cwd').symlink_to(root)
        (entry/'root').symlink_to('/')
        (entry/'stat').write_text(f'{pid} (test) S {supervisor} ' + '0 ' * 17 + str(ticks))
        (entry/'status').write_text(f'NSpid:\t{pid}\n')
        (entry/'cmdline').write_bytes(b'\0'.join(v.encode() for v in ('python', *commands[role][1:])) + b'\0')
    task = proc/str(supervisor)/'task'/str(supervisor)
    task.mkdir(parents=True)
    (task/'children').write_text(' '.join(str(pid) for role, (pid, _) in doc['group'].items() if role != 'supervisor'))
    evidence = tmp_path/'startup'
    capture.private_output(evidence, {'version': 1, 'boot_id': doc['boot'], 'pid': supervisor,
                           'start_ticks': doc['group']['supervisor'][1], 'environment': doc['environment']})
    diag = report()
    old = capture.read_capture(bundle_path)
    for row in diag['data']['items']:
        env_key = row['key']
        name = next(k for k, f in capture.ENV_FIELDS.items() if f.metadata['env'] == env_key)
        row['saved_value'] = safe_value(getattr(old.settings, name), env_key)
        source = old.sources.get(env_key, 'default')
        row['saved_source'] = source_label(source)
        if source == 'data/settings.env' and env_key in doc['environment']:
            row['saved_source'] += ' · 覆盖进程环境变量'
    for name in capture.ROLES:
        diag['data']['processes'][name]['loaded_at'] = datetime.now(timezone.utc).isoformat()
    diagnostics = tmp_path/'diagnostic'
    capture.private_output(diagnostics, diag)
    output = tmp_path/'out'
    capture.capture(supervisor, output, diagnostics, startup_evidence=evidence)
    assert output.stat().st_mode & 0o777 == 0o600
    assert capture.read_capture(output).configuration == old.configuration
    with pytest.raises(capture.LegacyCaptureError):
        capture.capture(supervisor, output, diagnostics, startup_evidence=evidence)
    with pytest.raises(capture.LegacyCaptureError):
        capture.read_capture(output).assert_stopped()
    diag['data']['items'][0]['saved_source'] = 'other process'
    diagnostics.write_text(json.dumps(diag))
    with pytest.raises(capture.LegacyCaptureError):
        capture.capture(supervisor, tmp_path/'rejected', diagnostics, startup_evidence=evidence)
    assert not (tmp_path/'rejected').exists()


def test_stopped_guard_excludes_old_p2_writer_until_transaction_ends(tmp_path, monkeypatch):
    from app.core.process_lock import FileLock

    path, _, _, root = bundle(tmp_path, monkeypatch)
    old = capture.read_capture(path)
    writer = FileLock(root/'data/settings.env.lock')
    with old.stopped_guard():
        assert not writer.acquire(blocking=False)
    assert writer.acquire(blocking=False)
    try:
        with pytest.raises(capture.LegacyCaptureError), old.stopped_guard():
            pytest.fail('an existing P2 writer must block migration')
    finally:
        writer.release()


def test_offline_docker_recognizes_readonly_backend_and_rejects_writable_overlay(tmp_path, monkeypatch):
    backend = tmp_path/'legacy-backend'
    data = tmp_path/'legacy-data'
    mounts = [
        {'Destination': '/app/backend', 'Type': 'bind', 'Source': str(backend), 'RW': False},
        {'Destination': '/app/data', 'Type': 'volume', 'Source': str(data), 'RW': True},
    ]
    def inspect(command, **options):
        import subprocess
        assert command[-1] == 'container' and 'inspect' in command
        value = json.dumps(mounts) if command[-2] == '{{json .Mounts}}' else 'container image 0 exited true'
        return subprocess.CompletedProcess(command, 0, stdout=value)
    monkeypatch.setattr(capture.subprocess, 'run', inspect)
    info, _, status = capture.docker_state('container')
    assert status == 'exited' and info['backend'] == str(backend) and info['data'] == str(data)
    mounts[0]['RW'] = True
    with pytest.raises(capture.LegacyCaptureError, match='只读挂载'):
        capture.docker_state('container')
