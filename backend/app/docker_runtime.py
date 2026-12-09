"""Run the four application roles together under one supervisor."""
from __future__ import annotations

import argparse
from contextlib import suppress
import json
import os
import signal
import subprocess
import sys
import time
from urllib.request import urlopen


def role_commands(host: str, port: int) -> dict[str, tuple[str, ...]]:
    python = sys.executable
    return {
        'web': (python, '-m', 'uvicorn', 'app.main:app', '--app-dir', 'backend',
                '--host', host, '--port', str(port), '--workers', '1'),
        'scheduler': (python, '-m', 'app.scheduler'),
        'worker': (python, '-m', 'app.worker'),
        'automation': (python, '-m', 'app.automation_worker'),
    }


def supervise(roles: dict[str, tuple[str, ...]], environment: dict[str, str]) -> int:
    processes: dict[str, subprocess.Popen] = {}
    stopping = False

    def request_stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signals = (signal.SIGTERM, signal.SIGINT)
    previous = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        for name, command in roles.items():
            if stopping:
                break
            processes[name] = subprocess.Popen(command, env=environment, start_new_session=True)
        while not stopping:
            for name, process in processes.items():
                if (status := process.poll()) is not None and not stopping:
                    print(f'[docker-runtime] {name} exited unexpectedly ({status})', file=sys.stderr, flush=True)
                    return 1
            time.sleep(0.2)
        return 0
    finally:
        # Let each role drain its own work before cleaning up any surviving descendants.
        for process in processes.values():
            with suppress(ProcessLookupError):
                process.terminate()
        deadline = time.monotonic() + 25
        for process in processes.values():
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=max(0, deadline - time.monotonic()))
        for process in processes.values():
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def health(host: str, port: int) -> int:
    address = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(host, host)
    if ':' in address:
        address = f'[{address}]'
    try:
        with urlopen(f'http://{address}:{port}/api/v1/health', timeout=3) as response:
            payload = json.load(response)
    except (OSError, ValueError):
        print('Web 或 PostgreSQL 尚未就绪', file=sys.stderr)
        return 1
    if isinstance(payload, dict) and payload.get('success') is True:
        data = payload.get('data')
        if isinstance(data, dict) and data.get('background_ready') is True:
            return 0
    print('应用后台角色尚未全部就绪', file=sys.stderr)
    return 1


def main() -> int:
    from app.config import PROCESS_ENVIRONMENT, Settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--health', action='store_true')
    args = parser.parse_args()
    settings = Settings()
    if args.health:
        return health(settings.app_host, settings.app_port)
    return supervise(role_commands(settings.app_host, settings.app_port), PROCESS_ENVIRONMENT)


if __name__ == '__main__':
    raise SystemExit(main())
