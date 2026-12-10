from tests.verified_role_fixtures import deployment_for_fixture
from app.database.postgres import PostgresDatabase
from app.database.coordination import CoordinationRepository


def new_user(repository, name='operator'):
    return repository.create_user(username=name, display_name='测试工人', password='p5-test-password',
                                  role='worker', now='2026-11-04T08:00:00+08:00')


def _acquire_process(cfg, start, results):
    with PostgresDatabase(cfg) as database:
        start.wait(10)
        results.put(CoordinationRepository(database).acquire('worker:test-consumer', ttl=10))


def _run_worker_process(cfg, ready, stop, results):
    import sqlite3
    import sys

    from tests.analysis_fakes import worker_settings_with_fake_model

    def forbidden(*args, **kwargs):
        raise AssertionError('formal Worker must never open SQLite')
    sqlite3.connect = forbidden
    from app.runtime.application import build_runtime
    from app.worker import WorkerProcess
    worker_settings_with_fake_model(cfg)
    runtime = build_runtime(deployment_for_fixture(cfg), role='worker')
    worker = WorkerProcess(runtime)
    try:
        worker.start()
        assert 'app.database.sqlite_history' not in sys.modules
        ready.set()
        while not stop.wait(0.1):
            worker.tick()
        results.put('ok')
    except BaseException as exc:
        results.put(type(exc).__name__ + ': ' + str(exc))
    finally:
        try:
            worker.stop()
        finally:
            runtime.close()
