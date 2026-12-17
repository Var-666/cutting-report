from tests.postgres_consumer_fixtures import fixture_process, record_cutting_reads
from concurrent.futures import ThreadPoolExecutor
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.scheduler_fixtures import advance, clock as clock

import pytest

from app.database.coordination import CoordinationRepository
from app.runtime.database import database_context
from app.worker import WorkerProcess


def execute(process, task):
    with process.scope():
        process._execute(task)
        assert process._flush_completions() == 1


@pytest.fixture
def periodic_worker(postgres_state, tmp_path, monkeypatch, request):
    from tests.analysis_fakes import model_analysis
    from app.modules.reports.analysis.llm import LlmService
    models = []

    def analyze(self, kind, context):
        models.append(kind)
        return model_analysis(kind, context)

    monkeypatch.setattr(LlmService, 'analyze_context', analyze)
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path, real=True, report_background_refresh_seconds=300,
        llm_enabled=getattr(request, 'param', False), llm_model='offline',
        llm_api_key='fixture', llm_base_url='https://offline.invalid/v1'), postgres_state))
    process.owner = process.repository.acquire(process.lease_name, ttl=60)
    line = process.runtime.database_runtime.current_context.lines['Cutter01']
    calls = record_cutting_reads(monkeypatch)
    payload = {'date': '2026-11-12', 'source_fingerprint': line.settings.source_fingerprint}
    try:
        yield process, payload, calls, models
    finally:
        process.stop()


@pytest.mark.parametrize('kind', ['analysis_leadership', 'analysis_workshop', 'analysis_equipment'])
def test_pending_rounds_merge_only_with_the_same_device_source_and_period(postgres_state, kind):
    queue = CoordinationRepository(postgres_state[0])
    payload = {'date': '2026-11-12', 'source_fingerprint': 'source-one'}
    assert queue.enqueue(kind, 'Cutter01', payload)
    assert queue.enqueue(kind, 'Cutter01', dict(reversed(list(payload.items()))))
    assert queue.task_counts() == {'completed': 1, 'pending': 1}
    assert queue.enqueue(kind, 'Cutter02', payload)
    assert queue.enqueue(kind, 'Cutter01', {**payload, 'source_fingerprint': 'source-two'})
    assert queue.enqueue(kind, 'Cutter01', {**payload, 'date': '2026-11-11'})
    assert queue.task_counts() == {'completed': 1, 'pending': 4}
    with queue.connect() as connection:
        assert connection.execute("SELECT last_error FROM background_tasks WHERE status='completed'").fetchone()['last_error'] == 'SUPERSEDED'


def test_concurrent_enqueues_keep_one_pending_round_and_do_not_touch_running_claim(postgres_state):
    queue = CoordinationRepository(postgres_state[0])
    payload = {'date': '2026-11-12', 'source_fingerprint': 'source-one'}
    owner = queue.acquire('worker:periodic-test', ttl=60)
    queue.enqueue('analysis_workshop', 'Cutter01', payload)
    running = queue.claim_task(owner, analysis=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(lambda _: queue.enqueue('analysis_workshop', 'Cutter01', payload), range(6)))
    assert queue.task_counts() == {'completed': 5, 'running': 1, 'pending': 1}
    assert queue.finish_task(running, owner)
    following = queue.claim_task(owner, analysis=True)
    assert following['task_id'] != running['task_id']
    assert queue.finish_task(following, owner)


def test_failed_periodic_analysis_retries_once_then_yields_to_the_next_round(periodic_worker, monkeypatch, clock):
    process, payload, _, _ = periodic_worker
    queue = process.repository
    reads = record_cutting_reads(monkeypatch, error=TimeoutError('source unavailable'))
    queue.enqueue('analysis_workshop', 'Cutter01', payload)
    first = queue.claim_task(process.owner, analysis=True)
    execute(process, first)
    assert queue.task_counts() == {'deferred': 1}
    queue.admit_deferred()
    assert queue.claim_task(process.owner, analysis=True) is None
    advance(clock, 30)
    queue.admit_deferred()
    second = queue.claim_task(process.owner, analysis=True)
    assert second['task_id'] == first['task_id'] and second['attempts'] == 2
    execute(process, second)
    assert len(reads) >= 2
    assert queue.task_counts() == {'blocked': 1}
    advance(clock, 300)
    queue.admit_deferred()
    assert queue.claim_task(process.owner, analysis=True) is None
    queue.enqueue('analysis_workshop', 'Cutter01', payload)
    fresh = queue.claim_task(process.owner, analysis=True)
    assert fresh['task_id'] != first['task_id'] and fresh['attempts'] == 1
    assert queue.finish_task(fresh, process.owner)


def test_new_round_supersedes_backing_off_analysis_without_waiting_for_its_retry(postgres_state, clock):
    queue = CoordinationRepository(postgres_state[0])
    owner = queue.acquire('worker:periodic-test', ttl=60)
    payload = {'date': '2026-11-12', 'source_fingerprint': 'source-one'}
    queue.enqueue('analysis_equipment', 'Cutter01', payload)
    failed = queue.claim_task(owner, analysis=True)
    queue.finish_task(failed, owner, 'AnalysisUnavailableError')
    advance(clock, 10)
    queue.enqueue('analysis_equipment', 'Cutter01', payload)
    assert queue.task_counts() == {'completed': 1, 'pending': 1}
    with queue.connect() as connection:
        assert connection.execute('SELECT last_error FROM background_tasks WHERE task_id=%s',
                                  (failed['task_id'],)).fetchone()['last_error'] == 'SUPERSEDED:AnalysisUnavailableError'
    fresh = queue.claim_task(owner, analysis=True)
    assert fresh['task_id'] != failed['task_id']
    queue.finish_task(fresh, owner)


@pytest.mark.parametrize(('kind', 'periodic_worker'), [
    ('analysis_leadership', True), ('analysis_workshop', True), ('analysis_equipment', True),
    ('current_refresh', False), ('leadership_refresh', False),
], indirect=['periodic_worker'])
def test_expired_periodic_work_does_not_call_its_business_handler(periodic_worker, kind, clock):
    process, payload, calls, models = periodic_worker
    queue = process.repository
    if kind == 'analysis_equipment':
        from datetime import date
        with process.scope(), process.runtime.configuration_runtime.operation():
            provider = database_context(process.runtime).lines['Cutter01'].cutting().report_provider
            provider.refresh_summary('energy:tasks', {'report_date': date.fromisoformat(payload['date'])})
        calls.clear()
    if kind == 'leadership_refresh':
        payload = {**payload, 'bootstrap': False}
    key = f'{kind}:Cutter01:old-round' if kind.endswith('_refresh') else None
    queue.enqueue(kind, 'Cutter01', payload, key=key)
    advance(clock, 300)
    task = queue.claim_task(process.owner, analysis=kind.startswith('analysis_'))
    execute(process, task)
    assert not calls and not models
    assert queue.task_counts() == {'completed': 1}
    queue.enqueue(kind, 'Cutter01', payload, key=f'{kind}:Cutter01:fresh-round' if key else None)
    fresh = queue.claim_task(process.owner, analysis=kind.startswith('analysis_'))
    execute(process, fresh)
    if kind.startswith('analysis_'):
        assert len(models) == 1
    else:
        assert calls
    assert all(identity.line_id == 'Cutter01' for identity, _ in calls)
    assert queue.task_counts() == {'completed': 2}


@pytest.mark.parametrize('key', [None, 'reconcile:Cutter01:2026-11-12:2026-10-01'])
def test_manual_and_historical_month_refreshes_are_not_expired(periodic_worker, key, clock):
    process, payload, calls, _ = periodic_worker
    payload = {**payload, 'date': '2026-10-01', 'bootstrap': True}
    process.repository.enqueue('leadership_refresh', 'Cutter01', payload, key=key)
    advance(clock, 3600)
    task = process.repository.claim_task(process.owner, analysis=False)
    execute(process, task)
    assert calls and all(identity.line_id == 'Cutter01' for identity, _ in calls)
    assert process.repository.task_counts() == {'completed': 1}
