from itertools import count
from tests.postgres_consumer_fixtures import fixture_process, schedule_round
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from tests.postgres_fixtures import state_settings
from app.runtime.database import database_context
from app.worker import WorkerProcess
from app.scheduler import SchedulerProcess


from tests.scheduler_fixtures import clock as clock
from tests.scheduler_fixtures import snapshot_plan_keys
from tests.scheduler_fixtures import trace_sql


def test_empty_and_backing_off_queues_do_not_acquire_a_write_transaction(postgres_state, tmp_path, monkeypatch, clock):
    from app.database.coordination import CoordinationRepository
    repository = CoordinationRepository(postgres_state[0])
    owner = repository.acquire('worker:consumer', ttl=300)
    statements = trace_sql(repository.database, monkeypatch)
    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False) is None
    assert repository.claim_task(owner, analysis=True) is None
    assert 'BEGIN IMMEDIATE' not in statements
    repository.enqueue('current_refresh', 'Cutter01', {}, capacity=0)
    statements.clear()
    repository.admit_deferred(capacity=0)
    assert 'BEGIN IMMEDIATE' not in statements
    repository.admit_deferred()
    task = repository.claim_task(owner, analysis=False)
    repository.finish_task(task, owner, 'test failure')
    statements.clear()
    clock[0] += 29
    clock[1] += 29
    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False) is None
    assert 'BEGIN IMMEDIATE' not in statements
    clock[0] += 1
    clock[1] += 1
    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False)['attempts'] == 2


def test_web_submissions_are_polled_each_tick_and_capacity_release_admits_deferred_early(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    from app.database.coordination import CoordinationRepository
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path),postgres_state))
    process.owner = process.repository.acquire('worker:consumer', ttl=30)
    received = []
    process.operations = process.analysis = SimpleNamespace(available=lambda: True, submit=lambda fn, task: received.append(task))
    admit = Mock(wraps=process.repository.admit_deferred)
    monkeypatch.setattr(process.repository, 'admit_deferred', admit)
    process.tick()
    assert admit.call_count == 1
    web = CoordinationRepository(process.repository.database)
    web.enqueue('current_refresh', 'Cutter01', {}, capacity=1)
    web.enqueue('current_refresh', 'Cutter02', {}, capacity=1)
    clock[0] += 1
    clock[1] += 1
    process.tick()
    assert admit.call_count == 1
    assert len(received) == 1
    clock[0] += 1
    clock[1] += 1
    process.tick()
    assert admit.call_count == 2
    assert [task['device_id'] for task in received] == ['Cutter01', 'Cutter02']
    process._completed.append((received[0], 'test failure'))
    clock[0] += 1
    clock[1] += 1
    process.tick()
    assert len(received) == 2
    assert process.repository.task_counts() == {'deferred': 1, 'running': 1}
    for _ in range(5):
        clock[0] += 1
        clock[1] += 1
        process.tick()
    assert admit.call_count == 4


def test_hotadded_shared_source_lines_plan_changes_and_retirement_keep_state_bounded(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    from app.models.database_sources import DatabaseSourceRequest
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True, welding=True, leadership_report_reconcile_hour=0),postgres_state), clock=count(0,10).__next__)
    schedule_round(process)
    untouched = process._next_due['current_refresh:Cutter01']
    context = process.runtime.database_runtime.current_context
    catalog = context.catalog
    third = catalog.get('Cutter02').model_copy(update={'id': 'Cutter03', 'device_id': 'physical-3', 'machine_no': 'Cutter03'})
    first_weld = catalog.get('welding').model_copy(update={'device_nos': (0,)})
    second_weld = first_weld.model_copy(update={'id': 'weld-2', 'device_nos': (2,)})
    catalog = catalog.model_copy(update={'lines': (*catalog.lines[:-1], third, first_weld, second_weld)})
    process.runtime.configuration_writer.save_lines(catalog, expected_revision=process.runtime.configuration_writer.repository.read().revision, updated_by='test-user')
    schedule_round(process)
    assert process._next_due['current_refresh:Cutter01'] is untouched
    with process.runtime.configuration_runtime.operation():
        planned = snapshot_plan_keys(process)
    planned_total = 9 + len(planned)  # Two periodic jobs per cutter and three global schedules.
    assert len(process._next_due) == planned_total
    retiring_keys = {key for key in planned if key.startswith('report_snapshot:weld-2:')}
    with process.repository.connect() as connection:
        assert {row['device_id'] for row in connection.execute('SELECT DISTINCT device_id FROM background_tasks')} >= {'Cutter03', 'weld-2'}
    retired = catalog.model_copy(update={'lines': tuple(line.model_copy(update={'enabled': False}) if line.id == 'weld-2' else line for line in catalog.lines)})
    process.runtime.configuration_writer.save_lines(retired, expected_revision=process.runtime.configuration_writer.repository.read().revision, updated_by='test-user')
    request = Mock(wraps=process.repository.request_snapshot_refresh)
    monkeypatch.setattr(process.repository, 'request_snapshot_refresh', request)
    schedule_round(process)
    assert len(process._next_due) == planned_total - len(retiring_keys)
    assert not retiring_keys.intersection(process._next_due)
    assert request.call_count == 0
    process.runtime.configuration_writer.save_lines(catalog, expected_revision=process.runtime.configuration_writer.repository.read().revision, updated_by='test-user')
    schedule_round(process)
    assert len(process._next_due) == planned_total
    assert request.call_count == 0  # Re-enabling finds already persisted work.
    old_keys = {key for key in planned if key.startswith(('report_snapshot:welding:', 'report_snapshot:weld-2:'))}
    source = process.runtime.database_runtime.current_context.database_sources.get('welding-production')
    process.runtime.configuration_writer.save_source(DatabaseSourceRequest.model_validate({**source.model_dump(), 'host': 'new.test'}), updated_by='test-user')
    schedule_round(process)
    assert request.call_count == len(old_keys)
    assert not old_keys.intersection(process._next_due)
    assert process._next_due['current_refresh:Cutter01'] is untouched
    provider = process.runtime.database_runtime.current_context.lines['weld-2'].report_provider
    original_plan = provider.refresh_plan
    monkeypatch.setattr(provider, 'refresh_plan', lambda: original_plan()[:-1])
    for _ in range(5):
        clock[0] += 86400
        clock[1] += 86400
        schedule_round(process)
        assert len(process._next_due) == planned_total - 1
        assert len(process._reconciled) == 6
        with process.runtime.configuration_runtime.operation():
            assert {key for key in process._next_due if key.startswith('report_snapshot:')} == snapshot_plan_keys(process)


def test_snapshot_plan_parameters_and_intervals_remain_independent_and_capacity_rejection_retries(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    from app.runtime.database import database_context
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, welding=True),postgres_state))
    provider = process.runtime.database_runtime.current_context.lines['welding'].report_provider
    payload = provider.refresh_plan()[0][0]
    other = {**payload, 'query': {**payload['query'], 'page': 2}}
    monkeypatch.setattr(provider, 'refresh_plan', lambda: [(payload, 30), (other, 60)])
    original = process.repository.request_snapshot_refresh
    attempts = []
    def reject_once(line_id, selected, *, interval):
        if line_id != 'welding':
            return original(line_id, selected, interval=interval)
        attempts.append(selected)
        return False if len(attempts) == 1 else original(line_id, selected, interval=interval)
    monkeypatch.setattr(process.repository, 'request_snapshot_refresh', reject_once)
    schedule_round(process)
    assert len(attempts) == 2
    schedule_round(process)
    assert len(attempts) == 3 and attempts[-1] == payload
    with process.repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='report_snapshot_refresh' AND device_id='welding'").fetchone()['count'] == 2
        connection.execute("UPDATE background_tasks SET status='completed' WHERE kind='report_snapshot_refresh' AND device_id='welding'")
    clock[0] += 30
    clock[1] += 30
    schedule_round(process)
    assert len(attempts) == 4 and attempts[-1] == payload
    clock[0] += 30
    clock[1] += 30
    schedule_round(process)
    assert len(attempts) == 5 and attempts[-1] == other


@pytest.mark.parametrize('jump', [-3600, 3600])
def test_wall_clock_steps_rebase_cached_deadlines_on_persisted_progress(postgres_state, tmp_path, clock, jump):
    from tests.line_fixtures import configuration
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True),postgres_state))
    schedule_round(process)
    clock[0] += jump
    clock[1] += 1
    schedule_round(process)
    with process.repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == (2 if jump < 0 else 4)
    assert process._next_due['current_refresh:Cutter01'].deadline == (3901 if jump < 0 else 301)


def test_imported_schedule_adopts_interval_without_changing_deadline(tmp_path, monkeypatch, clock, postgres_state):
    from app.database.coordination import CoordinationRepository
    database = postgres_state[0]
    due = clock[0] + 150
    with database.connect() as connection:
        connection.execute('INSERT INTO background_schedules(schedule_key,next_due) VALUES (%s,%s)',('current_refresh:Cutter01',due))
    repository = CoordinationRepository(database)
    assert repository.next_due('current_refresh:Cutter01',300) == due
    with database.connect() as connection:
        assert connection.execute('SELECT interval FROM background_schedules').fetchone()['interval'] == 300
    assert repository.next_due('current_refresh:Cutter01',300) == due
    assert repository.next_due('current_refresh:Cutter01',60) == due - 240


def test_snapshot_completion_updates_the_deadline_without_shared_memory(postgres_state, tmp_path, monkeypatch, clock):
    from tests.line_fixtures import configuration
    from app.runtime.database import database_context
    cfg=state_settings(configuration(tmp_path, welding=True),postgres_state)
    scheduler=fixture_process(SchedulerProcess, cfg)
    consumer=fixture_process(WorkerProcess, cfg)
    consumer.owner=consumer.repository.acquire('worker:consumer',ttl=600)
    payload=scheduler.runtime.database_runtime.current_context.lines['welding'].report_provider.refresh_plan()[0][0]
    scheduler._schedule_snapshot('welding',payload,300)
    task=consumer.repository.claim_task(consumer.owner,analysis=False)
    clock[0]+=15;clock[1]+=15
    consumer._completed.append((task,None))
    with consumer.scope(): consumer._flush_completions()
    calls=Mock(wraps=scheduler.repository.snapshot_refresh_due)
    monkeypatch.setattr(scheduler.repository,'snapshot_refresh_due',calls)
    clock[0]+=285;clock[1]+=285
    scheduler._schedule_snapshot('welding',payload,300)
    assert calls.call_count==1
    assert scheduler.repository.task_counts()=={'completed':1}
    clock[0]+=15;clock[1]+=15
    scheduler._schedule_snapshot('welding',payload,300)
    assert scheduler.repository.task_counts()=={'pending':1}
    assert not hasattr(consumer,'_next_due')


def test_retired_snapshot_task_finishes_without_recreating_its_removed_plan(postgres_state, tmp_path):
    from tests.line_fixtures import configuration
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path),postgres_state))
    process.owner = process.repository.acquire('worker:consumer', ttl=30)
    process.repository.enqueue('report_snapshot_refresh', 'welding', {})
    task = process.repository.claim_task(process.owner, analysis=False)
    with process.scope():
        process._execute(task)
        assert process._flush_completions() == 1
    assert process.repository.task_counts() == {'completed': 1}
    assert not hasattr(process, "_next_due")
