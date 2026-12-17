from app.database.coordination import CoordinationRepository
from tests.line_fixtures import configuration
from itertools import count
from tests.postgres_consumer_fixtures import fixture_process, schedule_round
from types import SimpleNamespace
import pytest
from tests.postgres_fixtures import state_settings
from app.worker import WorkerProcess
from app.scheduler import SchedulerProcess


from tests.scheduler_fixtures import advance, clock as clock, snapshot_plan_keys, trace_sql


def test_empty_and_backing_off_queues_do_not_write(postgres_state, monkeypatch, clock):
    repository = CoordinationRepository(postgres_state[0])
    owner = repository.acquire('worker:consumer', ttl=300)
    statements = trace_sql(repository.database, monkeypatch)

    def assert_read_only():
        assert statements
        assert not any(sql.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for sql in statements)

    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False) is None
    assert repository.claim_task(owner, analysis=True) is None
    assert_read_only()
    repository.enqueue('current_refresh', 'Cutter01', {}, capacity=0)
    statements.clear()
    repository.admit_deferred(capacity=0)
    assert_read_only()
    repository.admit_deferred()
    task = repository.claim_task(owner, analysis=False)
    repository.finish_task(task, owner, 'test failure')
    statements.clear()
    advance(clock, 29)
    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False) is None
    assert_read_only()
    advance(clock, 1)
    repository.admit_deferred()
    assert repository.claim_task(owner, analysis=False)['attempts'] == 2


def test_web_submissions_are_polled_each_tick_and_capacity_release_admits_deferred_early(postgres_state, tmp_path, monkeypatch, clock):
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path),postgres_state))
    process.owner = process.repository.acquire('worker:consumer', ttl=30)
    received = []
    process.operations = process.analysis = SimpleNamespace(available=lambda: True, submit=lambda fn, task: received.append(task))
    statements = trace_sql(process.repository.database, monkeypatch)

    def admissions():
        return sum("FROM background_tasks WHERE status='deferred' AND next_attempt" in sql for sql in statements)

    process.tick()
    assert admissions() == 1
    web = CoordinationRepository(process.repository.database)
    web.enqueue('current_refresh', 'Cutter01', {}, capacity=1)
    web.enqueue('current_refresh', 'Cutter02', {}, capacity=1)
    advance(clock, 1)
    process.tick()
    assert admissions() == 1
    assert len(received) == 1
    advance(clock, 1)
    process.tick()
    assert admissions() == 2
    assert [task['device_id'] for task in received] == ['Cutter01', 'Cutter02']
    process._completed.append((received[0], 'test failure'))
    advance(clock, 1)
    process.tick()
    assert len(received) == 2
    assert process.repository.task_counts() == {'deferred': 1, 'running': 1}
    for _ in range(5):
        advance(clock, 1)
        process.tick()
    assert admissions() == 4


def test_hotadded_shared_source_lines_plan_changes_and_retirement_keep_state_bounded(postgres_state, tmp_path, monkeypatch, clock):
    from app.models.database_sources import DatabaseSourceRequest
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True, welding=True, leadership_report_reconcile_hour=0),postgres_state), clock=count(0,10).__next__)
    schedule_round(process)
    writer = process.runtime.configuration_writer

    def save_lines(lines):
        writer.save_lines(lines, expected_revision=writer.repository.read().revision, updated_by='test-user')

    untouched = process._next_due['current_refresh:Cutter01']
    context = process.runtime.database_runtime.current_context
    catalog = context.catalog
    third = catalog.get('Cutter02').model_copy(update={'id': 'Cutter03', 'device_id': 'physical-3', 'machine_no': 'Cutter03'})
    first_weld = catalog.get('welding').model_copy(update={'device_nos': (0,)})
    second_weld = first_weld.model_copy(update={'id': 'weld-2', 'device_nos': (2,)})
    catalog = catalog.model_copy(update={'lines': (*catalog.lines[:-1], third, first_weld, second_weld)})
    save_lines(catalog)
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
    save_lines(retired)
    statements = trace_sql(process.repository.database, monkeypatch)

    def requests():
        return sum('SELECT status, updated_at, last_error FROM background_tasks' in sql for sql in statements)

    schedule_round(process)
    assert len(process._next_due) == planned_total - len(retiring_keys)
    assert not retiring_keys.intersection(process._next_due)
    assert requests() == 0
    save_lines(catalog)
    schedule_round(process)
    assert len(process._next_due) == planned_total
    assert requests() == 0  # Re-enabling finds already persisted work.
    old_keys = {key for key in planned if key.startswith(('report_snapshot:welding:', 'report_snapshot:weld-2:'))}
    source = process.runtime.database_runtime.current_context.database_sources.get('welding-production')
    writer.save_source(DatabaseSourceRequest.model_validate({**source.model_dump(), 'host': 'new.test'}), updated_by='test-user')
    schedule_round(process)
    assert requests() == len(old_keys)
    assert not old_keys.intersection(process._next_due)
    assert process._next_due['current_refresh:Cutter01'] is untouched
    save_lines(retired)
    for _ in range(5):
        advance(clock, 86400)
        schedule_round(process)
        assert len(process._next_due) == planned_total - len(retiring_keys)
        assert len(process._reconciled) == 6
        with process.runtime.configuration_runtime.operation():
            assert {key for key in process._next_due if key.startswith('report_snapshot:')} == snapshot_plan_keys(process)


def test_snapshot_plan_parameters_and_intervals_remain_independent_and_capacity_rejection_retries(postgres_state, tmp_path, clock):
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, welding=True),postgres_state))
    provider = process.runtime.database_runtime.current_context.lines['welding'].report_provider
    payload = provider.refresh_plan()[0][0]
    other = {**payload, 'query': {**payload['query'], 'page': 2}}
    queue = process.repository

    def schedule_both():
        process._schedule_snapshot('welding', payload, 30)
        process._schedule_snapshot('welding', other, 60)

    def active():
        return [queue.snapshot_refresh_status('welding', item)[0] for item in (payload, other)]

    for page in range(64):
        assert queue.request_snapshot_refresh('filler', {**payload, 'query': {'page': page}})
    process._schedule_snapshot('welding', payload, 30)
    assert active() == [False, False]
    with queue.connect() as connection:
        connection.execute("DELETE FROM background_tasks WHERE device_id='filler'")
    process._schedule_snapshot('welding', other, 60)
    assert active() == [False, True]
    schedule_both()
    assert active() == [True, True]
    with queue.connect() as connection:
        assert connection.execute("UPDATE background_tasks SET status='completed' WHERE device_id='welding'").rowcount == 2
    advance(clock, 30)
    schedule_both()
    assert active() == [True, False]
    advance(clock, 30)
    schedule_both()
    assert active() == [True, True]


@pytest.mark.parametrize('jump', [-3600, 3600])
def test_wall_clock_steps_rebase_cached_deadlines_on_persisted_progress(postgres_state, tmp_path, clock, jump):
    process = fixture_process(SchedulerProcess, state_settings(configuration(tmp_path, real=True),postgres_state))
    schedule_round(process)
    clock[0] += jump
    clock[1] += 1
    schedule_round(process)
    with process.repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='current_refresh'").fetchone()['count'] == (2 if jump < 0 else 4)
    assert process._next_due['current_refresh:Cutter01'].deadline == (3901 if jump < 0 else 301)


def test_imported_schedule_adopts_interval_without_changing_deadline(clock, postgres_state):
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
    cfg=state_settings(configuration(tmp_path, welding=True),postgres_state)
    scheduler=fixture_process(SchedulerProcess, cfg)
    consumer=fixture_process(WorkerProcess, cfg)
    consumer.owner=consumer.repository.acquire('worker:consumer',ttl=600)
    payload=scheduler.runtime.database_runtime.current_context.lines['welding'].report_provider.refresh_plan()[0][0]
    scheduler._schedule_snapshot('welding',payload,300)
    task=consumer.repository.claim_task(consumer.owner,analysis=False)
    advance(clock, 15)
    consumer._completed.append((task,None))
    with consumer.scope(): consumer._flush_completions()
    statements = trace_sql(scheduler.repository.database, monkeypatch)
    advance(clock, 285)
    scheduler._schedule_snapshot('welding',payload,300)
    assert sum('SELECT status, updated_at FROM background_tasks' in sql for sql in statements) == 1
    assert scheduler.repository.task_counts()=={'completed':1}
    advance(clock, 15)
    scheduler._schedule_snapshot('welding',payload,300)
    assert scheduler.repository.task_counts()=={'pending':1}
    assert not hasattr(consumer,'_next_due')


def test_retired_snapshot_task_finishes_without_recreating_its_removed_plan(postgres_state, tmp_path):
    process = fixture_process(WorkerProcess, state_settings(configuration(tmp_path),postgres_state))
    process.owner = process.repository.acquire('worker:consumer', ttl=30)
    process.repository.enqueue('report_snapshot_refresh', 'welding', {})
    task = process.repository.claim_task(process.owner, analysis=False)
    with process.scope():
        process._execute(task)
        assert process._flush_completions() == 1
    assert process.repository.task_counts() == {'completed': 1}
    assert not hasattr(process, "_next_due")
