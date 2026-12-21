"""Offline P2 migration evidence. Never inspect another process's environment."""
from __future__ import annotations

import ast
import functools
import hashlib
import io
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

if __name__ == "__main__":
    # Use this script's migration helpers without changing the old program's PYTHONPATH on exec.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import ENV_FIELDS, Settings
from app.configuration.legacy import load_environment, load_settings
from app.database.source_registry import DatabaseSourceRegistry
from app.device_config import load_line_catalog
from app.modules.automation.runtime import HOT_SETTINGS, validate_automation_settings
from app.runtime.database import validate_sources
from dotenv.parser import parse_stream
from dotenv.variables import Variable, parse_variables

if TYPE_CHECKING:
    from app.models.business_configuration import BusinessConfiguration


# Match the value and source labels produced by the pre-migration 016 application.
SOURCE_LABELS = {"default": "程序默认值", "process": "进程环境变量", ".env": ".env",
                 "data/settings.env": "data/settings.env（管理页面保存）", "runtime": "运行时更新",
                 "postgresql": "PostgreSQL 已核验业务配置", "derived": "运行配置推导"}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source, "未知")


def safe_value(value, key=""):
    # Strings may contain URL userinfo, query tokens or authentication material.
    # Text is status-only except for a small set of non-credential formats.
    if isinstance(value, (bool, int)) or isinstance(value, float) and math.isfinite(value):
        return value
    visible = {
        "APP_ENV", "APP_TIMEZONE", "APP_DATA_SOURCE_MODE", "APP_EFFECTIVE_DATA_SOURCE_MODE", "WELD_DB_TIMEZONE",
        "ENERGY_GAS_UNIT", "ENERGY_ELECTRICITY_UNIT", "ENERGY_GAS_FACTOR", "ENERGY_ELECTRICITY_FACTOR",
        "ENERGY_SAMPLING_CHANGE_AT", "FILE_SOURCE_MODE",
    }
    # Only validated, credential-free formats are displayed as text.
    if key in visible and isinstance(value, str) and re.fullmatch(r"[\w./:+³-]{1,80}", value):
        return value
    return "已配置" if value else "未配置"


PROC = Path('/proc')
FILES = ('.env', 'data/settings.env')
KEYS = {f.metadata['env'] for f in ENV_FIELDS.values()}
ROLES = {'web', 'scheduler', 'worker', 'automation'}
ALLOWED = KEYS | {'PYTHON_DOTENV_DISABLED'}
P2 = {
    'docker_runtime': {'bc7d3b1aaaaab508608c01916d1bf8cb5b9079b7bb7d2d98ddd2cad8990a6a3d'},
    'config': {'1838ac2ad3d0e061fef12a8196907d107f6a19713a17c475cdcf0e84cfb7b5bc'},
    'configuration_sources': {'f08b9e5f3a3fed39cadaed2bde6f0d04877d2aa3e55d4c9d8f2e2ef3a23e7651'},
    'configuration_loader': {'1ae8ca4a5768d057f2ac1a2d6677d1d587b3e0c388b0194a1b4a78a3a4edcf30',
                             '3feee81326894576aff026450cf10e8f339d94f29b2c8fa9657e1fec130e3ac4'},
}


def validate_values(settings: Settings, values: dict) -> set[str]:
    """Validate legacy evidence without reading files, opening clients or exposing original values."""
    from app.modules.reports.cache_policy import valid_reconcile_hour

    invalid = set()
    try:
        catalog = load_line_catalog(settings.production_lines_json)
    except ValueError:
        invalid.add('PRODUCTION_LINES_JSON')
        catalog = None
    try:
        registry = DatabaseSourceRegistry.from_json(settings.database_sources_json)
        if catalog is not None:
            validate_sources(settings, catalog, registry)
    except ValueError:
        invalid.add('DATABASE_SOURCES_JSON')
    for name, item in ENV_FIELDS.items():
        key = item.metadata["env"]
        value = getattr(settings, name)
        raw = values.get(key)
        if isinstance(value, bool) and raw is not None and raw.strip().lower() not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            invalid.add(key)
        if (isinstance(value, (int, float)) and not isinstance(value, bool)
                and (not math.isfinite(value) or value < 0 or (key.endswith("_PORT") and not 1 <= value <= 65535))):
            invalid.add(key)
    try:
        validate_automation_settings(settings)
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_url=False):
            name = error["loc"][0] if error["loc"] else None
            invalid.update(key for key, (field, _) in HOT_SETTINGS.items()
                           if name is None or field == name or name == "smtp_timeout_seconds" and field == "smtp_timeout")
    if settings.smtp_use_tls and settings.smtp_use_ssl:
        invalid.update({"SMTP_USE_TLS", "SMTP_USE_SSL"})
    required = []
    if settings.smtp_enabled:
        required.extend([("SMTP_HOST", settings.smtp_host), ("SMTP_FROM_EMAIL", settings.smtp_from_email if "@" in settings.smtp_from_email else "")])
    if settings.llm_enabled:
        required.extend((("LLM_API_KEY", settings.llm_api_key), ("LLM_BASE_URL", settings.llm_base_url),
                         ("LLM_MODEL", settings.llm_model)))
    invalid.update(key for key, value in required if not value)
    try:
        ZoneInfo(settings.timezone)
    except (ValueError, ZoneInfoNotFoundError):
        invalid.add("APP_TIMEZONE")
    if not valid_reconcile_hour(settings.leadership_report_reconcile_hour):
        invalid.add("LEADERSHIP_REPORT_RECONCILE_HOUR")
    if settings.file_source_mode not in {"disabled", "local", "http", "mock"}:
        invalid.add("FILE_SOURCE_MODE")
    return invalid


class LegacyCaptureError(ValueError):
    """Contains no values or raw exception messages."""


def require(ok, reason: str) -> None:
    if not ok:
        raise LegacyCaptureError(reason)


def boundary(fn):
    @functools.wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except LegacyCaptureError:
            raise
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, subprocess.SubprocessError):
            raise LegacyCaptureError('旧配置证据不可读、格式无效或无法验证') from None
    return checked


def read_file(path: Path, *, private=False) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode), '输入不是普通文件')
        if private:
            require(info.st_uid == os.geteuid() and not info.st_mode & 0o077, '维护文件必须为当前用户私有')
        value = f.read(8 * 1024 * 1024 + 1)
        require(len(value) <= 8 * 1024 * 1024, '维护输入过大')
        return value.decode()


def frozen(root: Path, relative: str):
    path = root / relative
    require(path.parent == root or not path.parent.is_symlink(), '不支持符号链接配置目录')
    try:
        return read_file(path)
    except FileNotFoundError:
        return None


def boot():
    return (PROC / 'sys/kernel/random/boot_id').read_text().strip()


def identity(pid):
    require(type(pid) is int and pid > 0, 'PID 无效')
    data = (PROC / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
    return int(data[1]), int(data[19])


def role(pid):
    args = (PROC / str(pid) / 'cmdline').read_bytes().split(b'\0')
    if not re.fullmatch(rb'python(?:[23](?:\.\d+)?)?', args[0].rsplit(b'/', 1)[-1]):
        return None
    if args[1:2] != [b'-m']:
        return None
    modules = {b'app.docker_runtime': 'supervisor', b'app.worker': 'worker',
               b'app.scheduler': 'scheduler', b'app.automation_worker': 'automation'}
    if args[2:7] == [b'uvicorn', b'app.main:app', b'--factory', b'--app-dir', b'backend']:
        return 'web'
    return modules.get(args[2]) if len(args) == 4 else None


def process_start(ticks):
    line, = [line for line in (PROC/'stat').read_text().splitlines() if line.startswith('btime ')]
    return int(line.split()[1]) + ticks / os.sysconf('SC_CLK_TCK')


def private_output(path: Path, doc: dict) -> None:
    # Exclusive creation: never clobber an operator's original or a previous archive.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'w') as out:
        json.dump(doc, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())


@boundary
def launch_with_evidence(path: Path) -> None:
    """Optional operator launcher: record only our own application inputs, then exec P2 in place."""
    pid = os.getpid()
    private_output(path, {'version': 1, 'boot_id': boot(), 'pid': pid, 'start_ticks': identity(pid)[1],
                          'environment': {k: os.environ[k] for k in ALLOWED if k in os.environ}})
    os.execv(sys.executable, [sys.executable, '-m', 'app.docker_runtime'])


def group(pid):
    require(role(pid) == 'supervisor', '不支持的旧版监督进程')
    children = (PROC / str(pid) / 'task' / str(pid) / 'children').read_text().split()
    result = {}
    for child in map(int, children):
        parent, ticks = identity(child)
        name = role(child)
        require(parent == pid and name in ROLES and name not in result, '角色身份不匹配')
        require(os.path.samefile(PROC/str(pid)/'cwd', PROC/str(child)/'cwd'), '角色工作目录不一致')
        result[name] = [child, ticks]
    require(set(result) == ROLES, '必须有四个运行角色')
    return {**result, 'supervisor': [pid, identity(pid)[1]]}


def inspect_docker(container, template):
    require(isinstance(container, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*', container), '容器标识无效')
    return subprocess.run(['docker', '--host', 'unix:///var/run/docker.sock', 'inspect', '--type', 'container',
                           '--format', template, container], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=10, text=True).stdout.strip()


def docker_state(container):
    row = inspect_docker(container, '{{.Id}} {{.Image}} {{.State.Pid}} {{.State.Status}} {{.HostConfig.ReadonlyRootfs}}')
    cid, image, pid, status, readonly = row.split()
    require(readonly == 'true', '容器根文件系统必须只读')
    mounts = json.loads(inspect_docker(cid, '{{json .Mounts}}'))
    require(not any(m['Destination'] in ('/', '/app', '/app/.env', '/app/data/settings.env')
                    or m['Destination'].startswith('/app/backend/') for m in mounts), '不支持覆盖旧代码或配置文件的挂载')
    data, = [m['Source'] for m in mounts if m['Destination'] == '/app/data']
    backend = [m for m in mounts if m['Destination'] == '/app/backend']
    require(Path(data).is_absolute(), '无法核实持久卷')
    require(not backend or (len(backend) == 1 and backend[0]['Type'] == 'bind'
            and backend[0]['RW'] is False and Path(backend[0]['Source']).is_absolute()), '无法核实旧后端只读挂载')
    return {'id': cid, 'image': image, 'data': data,
            'backend': backend[0]['Source'] if backend else None}, int(pid), status


def code_identity(backend: Path) -> dict[str, str]:
    found = {name: hashlib.sha256((backend/'app'/f'{name}.py').read_bytes()).hexdigest() for name in P2}
    require(all(digest in P2[name] for name, digest in found.items()), '不支持或无法验证的旧版部署')
    return found


ADDRESS_KEYS = {'ENERGY_API_BASE_URL', 'FILE_HTTP_BASE_URL', 'FILE_SERVER_HOST'}


def address_defaults(path: Path) -> dict[str, str]:
    """Read only literal address defaults from the pinned P2 module, without importing it."""
    source = path.read_bytes()
    require(hashlib.sha256(source).hexdigest() in P2['config'], '无法核验旧版配置默认值')
    tree = ast.parse(source)
    constants = {node.targets[0].id: node.value for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    defaults = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != 'configuration_field':
            continue
        key, default = node.args[:2]
        if isinstance(key, ast.Constant) and key.value in ADDRESS_KEYS:
            value = constants[default.id] if isinstance(default, ast.Name) else default
            defaults[key.value] = ast.literal_eval(value)
    require(defaults.keys() == ADDRESS_KEYS, '旧版地址默认值不完整')
    return defaults


def previous_defaults(doc: dict) -> dict[str, str]:
    """Captures made before address defaults were archived still need their original P2 code."""
    container = doc['docker']
    if not container:
        return address_defaults(Path(doc['root']) / 'backend/app/config.py')
    if container['backend']:
        return address_defaults(Path(container['backend']) / 'app/config.py')
    # An image-only installation has no host bind mount after shutdown.
    require(re.fullmatch(r'[0-9a-f]{64}', container['id']), '无法核验旧容器标识')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'config.py'
        subprocess.run(['docker', '--host', 'unix:///var/run/docker.sock', 'cp',
                        container['id'] + ':/app/backend/app/config.py', str(path)],
                       check=True, timeout=10, stderr=subprocess.DEVNULL)
        return address_defaults(path)


def check_report(report):
    require(report['success'] is True, '缺少成功的管理员配置诊断')
    data = report['data']
    require(data['consistent'] is True and data['errors'] == [], '运行配置存在不一致或错误')
    versions = data['processes']
    require(versions['web']['loaded_at'] and all(versions[r]['available'] is True and
            versions[r]['state'] == 'running' for r in ROLES - {'web'}), '角色诊断不完整')
    consumers = versions['consumers']
    require(consumers and all(v['available'] is True and v['state'] == 'running' for v in consumers.values()),
            'Consumer 诊断不完整')
    rows = data['items']
    require(KEYS <= {r['key'] for r in rows} and len({r['key'] for r in rows}) == len(rows), '字段诊断不完整')
    for row in rows:
        require(row['valid'] is True and row['process_mismatch'] is False and row['restart_required'] is False
                and row['status'] in ('effective', 'unconfigured'), '配置未在所有角色生效')
        p = row['processes']
        require(p['consumers'].keys() == consumers.keys(), 'Consumer 字段不完整')
        for v in [*(p[r] for r in ROLES), *p['consumers'].values()]:
            require(v['matches_saved'] is True and v['status'] in ('effective', 'unconfigured'), '配置仍有待生效项')


def model(doc):
    from app.models.business_configuration import BusinessConfiguration

    process = doc['environment']
    require(isinstance(process, dict) and process.keys() <= ALLOWED and all(isinstance(v, str) for v in process.values()),
            '启动交接仅支持应用声明的环境变量')
    files = doc['files']
    require(set(files) == set(FILES), '配置快照不完整')
    # A reference to an arbitrary process variable cannot be resolved from an app-only handoff.
    for binding in parse_stream(io.StringIO(files['.env'] or '')):
        require(not any(isinstance(a, Variable) and a.name not in ALLOWED for a in parse_variables(binding.value or '')),
                '根配置含无法独立证明的插值变量')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'data').mkdir()
        for key in FILES:
            if files[key] is not None:
                (root / key).write_text(files[key], encoding='utf8')
        values, _, errors = load_environment(root, process)
        require(not errors, '旧配置文件解析失败')
        defaults = doc['address_defaults']
        require(isinstance(defaults, dict) and defaults.keys() == ADDRESS_KEYS
                and all(isinstance(value, str) for value in defaults.values()), '旧版地址默认值不完整')
        settings = load_settings(root, process, address_defaults=defaults)
        require(not validate_values(settings, values), '旧配置校验失败')
        config = BusinessConfiguration.from_settings(settings)
    return replace(settings, project_root=Path(doc['root'])), config


@dataclass(repr=False)
class LegacyCapture:
    configuration: BusinessConfiguration
    settings: Settings
    sources: Mapping[str, str]
    _doc: dict = field(repr=False)

    @boundary
    def replay_export(self, runtime_text: str) -> BusinessConfiguration:
        """Replay exported bytes with both original startup inputs, never the live deployment."""
        files = {**self._doc['files'], 'data/settings.env': runtime_text}
        settings, configuration = model({**self._doc, 'files': files})
        # Every export writes POSTGRES_HOST, even when its value equals the deployment default.
        require(settings.origin.sources.get('POSTGRES_HOST') == 'data/settings.env',
                '旧实例不会读取导出的运行文件，禁止回退 Schema')
        return configuration

    @contextmanager
    def stopped_guard(self) -> Iterator[None]:
        """Hold the same flock as the old settings writer throughout the maintenance transaction."""
        import fcntl

        self.assert_stopped()
        doc = self._doc
        data = Path(doc['docker']['data']) if doc['docker'] else Path(doc['root'])/'data'
        require(not data.is_symlink(), '不支持符号链接配置目录')
        try:
            handle = os.fdopen(os.open(data/'settings.env.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
                                       | os.O_NONBLOCK, 0o600), 'rb+')
        except OSError:
            raise LegacyCaptureError('无法取得旧配置写入锁') from None
        with handle:
            require(stat.S_ISREG(os.fstat(handle.fileno()).st_mode), '旧配置锁不是普通文件')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise LegacyCaptureError('旧配置写入者仍持有文件锁') from None
            self.assert_stopped()
            yield

    @boundary
    def assert_stopped(self) -> None:
        doc = self._doc
        require(boot() == doc['boot'], '主机已改变或重启，需重新封存')
        for pid, ticks in doc['group'].values():
            try:
                live = identity(pid)[1]
            except FileNotFoundError:
                continue
            require(live != ticks, '旧角色尚未停止')
        container = doc['docker']
        if container:
            current, _, status = docker_state(container['id'])
            require(current == container and status == 'exited', '原容器未停止或持久卷改变')
            if current['backend']:
                require(code_identity(Path(current['backend'])) == doc['code'], '停机后只读挂载的旧代码已改变')
            # A replacement container can hold the same old volume while the original is exited.
            running = subprocess.run(['docker', '--host', 'unix:///var/run/docker.sock', 'ps', '-q', '--no-trunc'],
                                     check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     timeout=10, text=True).stdout.split()
            for other in running:
                mounts = json.loads(inspect_docker(other, '{{json .Mounts}}'))
                require(all(not m.get('RW') or not m.get('Source') or not os.path.samefile(m['Source'], current['data'])
                            for m in mounts), '原数据卷仍挂载于运行中的可写容器')
            require(frozen(Path(current['data']), 'settings.env') == doc['files'][FILES[1]], '停机后配置已改变')
        else:
            root = Path(doc['root'])
            require([root.stat().st_dev, root.stat().st_ino] == doc['root_id'], '部署目录已改变')
            require(code_identity(root/'backend') == doc['code'], '停机后旧代码已改变')
            require(all(frozen(root, k) == doc['files'][k] for k in FILES), '停机后配置已改变')
            for item in PROC.iterdir():
                if item.name.isdecimal():
                    try:
                        if os.path.samefile(item / 'cwd', root):
                            require(role(int(item.name)) is None, '部署中已有重新启动的角色')
                    except FileNotFoundError:
                        continue


@boundary
def read_capture(path: Path) -> LegacyCapture:
    doc = json.loads(read_file(path, private=True))
    require(doc['version'] == 1 and doc['boot'] == boot(), '封存版本或所在主机不匹配')
    require(set(doc['group']) == ROLES | {'supervisor'}, '缺少已核验角色')
    require(set(doc['code']) == P2.keys() and all(digest in P2[name] for name, digest in doc['code'].items()), '无法核验旧代码')
    if 'address_defaults' not in doc:
        doc['address_defaults'] = previous_defaults(doc)
    settings, config = model(doc)
    return LegacyCapture(config, settings, settings.origin.sources, doc)


@boundary
def capture(supervisor_pid: int, destination: Path, diagnostics: Path, *,
            startup_evidence: Path, docker_container: str | None = None) -> None:
    roles = group(supervisor_pid)
    start = json.loads(read_file(startup_evidence, private=True))
    pidns = (PROC/str(supervisor_pid)/'status').read_text().splitlines()
    nested = next((line.split()[1:] for line in pidns if line.startswith('NSpid:')), [])
    allowed_pids = {supervisor_pid}
    if docker_container and nested:
        allowed_pids.add(int(nested[-1]))
    require(start['version'] == 1 and start['boot_id'] == boot() and
            start['pid'] in allowed_pids and start['start_ticks'] == roles['supervisor'][1], '启动交接与实际监督进程不一致')
    cwd = PROC / str(supervisor_pid) / 'cwd'
    docker = None
    if docker_container:
        docker, init, status = docker_state(docker_container)
        require(status == 'running' and init in (supervisor_pid, identity(supervisor_pid)[0]), '容器身份不匹配')
        require(os.path.samefile(cwd, PROC/str(supervisor_pid)/'root/app') and
                os.path.samefile(cwd/'data', docker['data']), '容器部署路径不匹配')
    else:
        require(os.path.samefile(PROC/str(supervisor_pid)/'root', '/'), '容器部署必须显式指定容器')
    if docker and docker['backend']:
        require(os.path.samefile(cwd/'backend', docker['backend']), '旧后端挂载身份不一致')
    found = code_identity(cwd/'backend')
    files = {k: frozen(cwd, k) for k in FILES}
    modified = diagnostics.stat().st_mtime
    require(0 <= time.time() - modified <= 120, '请重新导出最新管理员配置诊断')
    for key in FILES:
        if files[key] is not None:
            require((cwd/key).stat().st_mtime <= modified, '配置已改变，请重新获取诊断')
    report = json.loads(read_file(diagnostics, private=True))
    check_report(report)
    for name in ROLES:
        loaded = datetime.fromisoformat(report['data']['processes'][name]['loaded_at']).timestamp()
        require(process_start(roles[name][1]) - 2 <= loaded <= modified + 1, '诊断不属于当前运行批次')
    doc = {'version': 1, 'boot': boot(), 'group': roles, 'root': str(cwd.resolve()),
           'root_id': [cwd.stat().st_dev, cwd.stat().st_ino], 'docker': docker,
           'environment': start['environment'], 'files': files, 'code': found,
           'address_defaults': address_defaults(cwd / 'backend/app/config.py')}
    settings, _ = model(doc)
    rows = {row['key']: row for row in report['data']['items']}
    for name, item in ENV_FIELDS.items():
        key = item.metadata['env']
        value = getattr(settings, name)
        source = settings.origin.sources.get(key, 'default')
        if isinstance(value, (int, float)) and not isinstance(value, bool) and key in settings.origin.empty_keys:
            source = 'default'
        label = source_label(source)
        if source == 'data/settings.env' and key in start['environment']:
            label += ' · 覆盖进程环境变量'
        require(rows[key]['saved_value'] == safe_value(value, key) and rows[key]['saved_source'] == label,
                '启动交接与现场配置诊断不一致')
    require(group(supervisor_pid) == roles and all(frozen(cwd, k) == files[k] for k in FILES), '封存期间部署已改变')
    private_output(destination, doc)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='由部署启动器显式调用；环境仅从当前应用启动进程取得')
    parser.add_argument('--launch-with-evidence', required=True, type=Path)
    try:
        launch_with_evidence(parser.parse_args().launch_with_evidence)
    except LegacyCaptureError as error:
        parser.exit(2, f'{error}\n')
