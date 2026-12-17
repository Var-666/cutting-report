from psycopg import OperationalError
from tests.postgres_fixtures import reject_write
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.operations_logging import configured_logging, operation_context
from app.database.operations import OperationsRepository
from app.models.operations import IncidentFilters
from app.modules.energy.client import EnergyApiError
from app.services.operations_service import BUSINESS_ERROR_CODES, RECOVERY_EVIDENCE
from app.modules.energy.history import EnergyHistoryWorker
from tests.energy_period_fixtures import NOW, service


def worker_and_clock(tmp_path, state_database):
    energy, _ = service(tmp_path, state_database)
    now = [NOW]
    energy.clock = lambda: now[0]
    return EnergyHistoryWorker(energy.settings, energy), now


def test_failed_month_does_not_drop_other_months_and_backoff_survives_requests(tmp_path, state_database, monkeypatch):
    worker, now = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 7, 1), date(2026, 8, 1))
    calls = []

    read = worker.service.client.fetch_observed
    def fetch(ids, start, end, **kwargs):
        month = (start.date() + timedelta(days=1)).replace(day=1)
        calls.append(month)
        if month.month == 8:
            raise EnergyApiError("platform unavailable")
        return read(ids, start, end, **kwargs)

    monkeypatch.setattr(worker.service.client, "fetch_observed", fetch)
    failed = worker._claim()
    worker._process(failed)
    assert not worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    other = worker._claim()
    assert other["report_month"] == "2026-07-01"
    worker._process(other)
    assert worker._claim() is None
    now[0] += timedelta(seconds=30)
    retry = worker._claim()
    assert retry["report_month"] == failed["report_month"]
    assert retry["attempt_count"] == 2
    assert retry["last_error_code"] == "EnergyApiError"
    assert calls == [date(2026, 8, 1), date(2026, 7, 1)]


def test_repeated_energy_failure_links_to_task_and_recovers_only_for_that_source(tmp_path, state_database):
    worker, now = worker_and_clock(tmp_path, state_database)
    now[0] = datetime.now(UTC)
    month = worker.service.now().date().replace(day=1)
    assert worker.schedule_range(month, month)

    worker.service.client.error = EnergyApiError("platform unavailable")
    repository = OperationsRepository(state_database)
    failure_code = 'ENERGY_HISTORY_SYNC_FAILED'
    with configured_logging(tmp_path, 'worker', 'energy-test') as logs:
        worker._process(worker._claim())
        assert logs.incidents.empty()
        now[0] += timedelta(seconds=31)
        with operation_context(task_id='energy-task-retry', related_kind='background'):
            worker._process(worker._claim())
        item = logs.incidents.get_nowait()
        assert item['error_code'] == failure_code and item['resource_id'] == month.isoformat()
        assert item['task_id'] == 'energy-task-retry'
        other = {**item, 'id': 'other-energy-failure', 'source_id': 'energy:' + '0' * 64}
        repository.record([item, other])

    assert repository.list(IncidentFilters(error_code=failure_code, status='open'))['total'] == 2
    assert not repository.business_status(now[0].isoformat(), BUSINESS_ERROR_CODES)[1]
    now[0] += timedelta(seconds=61)
    worker.service.client.error = None
    worker._process(worker._claim())
    _, recoveries = repository.business_status(now[0].isoformat(), BUSINESS_ERROR_CODES)
    evidence, = recoveries
    assert evidence['recovered_at'] == now[0].replace(microsecond=0)
    evidence['evidence'] = RECOVERY_EVIDENCE[evidence['component']]
    repository.observe([], [], recoveries, now[0])
    assert repository.get(item['id'])['status'] == 'recovered'
    assert repository.get(other['id'])['status'] == 'open'


def test_restart_recovers_running_claim_and_fences_late_completion(tmp_path, state_database):
    worker, now = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    old = worker._claim()
    replacement = EnergyHistoryWorker(worker.settings, worker.service)
    from app.database.coordination import CoordinationRepository
    from app.database.postgres import execution_scope
    owner = CoordinationRepository(state_database).acquire('worker:energy-restart', ttl=30)
    with execution_scope(state_database, 'worker:energy-restart', owner):
        replacement.repository.recover_history_queue(replacement.source_key, replacement._now())
        new = replacement._claim()
        assert new["report_month"] == old["report_month"]
        assert new["claim_token"] != old["claim_token"]
        assert not worker.repository.reschedule_history_month(old, worker._now(), worker._now())
        assert replacement.repository.reschedule_history_month(new, replacement._now(), replacement._now())


def test_month_requests_persist_and_atomic_claim_has_one_winner(tmp_path, state_database):
    worker, now = worker_and_clock(tmp_path, state_database)
    assert worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    second = EnergyHistoryWorker(worker.settings, worker.service)
    assert not second.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda item: item._claim(), [worker, second]))
    assert sum(claim is not None for claim in claims) == 1
    assert second.is_syncing_range(date(2026, 8, 1), date(2026, 8, 31))


def test_successful_partial_fetch_remains_scheduled_without_spinning(tmp_path, state_database):
    worker, now = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    worker.service.client.rows = []
    worker._process(worker._claim())
    assert worker._claim() is None
    assert not worker.is_syncing_range(date(2026, 8, 1), date(2026, 8, 31))
    now[0] += timedelta(seconds=worker.settings.leadership_report_history_cache_seconds)
    assert worker._claim()["report_month"] == "2026-08-01"


def test_completion_write_retry_does_not_repeat_external_query(tmp_path, state_database, postgres_state):
    worker, now = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    claim = worker._claim()
    with (reject_write(postgres_state, 'energy_history_queue', when="NEW.status='pending'"),
          pytest.raises(OperationalError)):
        worker._process(claim)
    assert worker._pending_finish is not None
    worker.flush_pending_finish()
    assert worker._pending_finish is None
    assert len(worker.service.client.calls) == 1
    assert worker._claim() is None


def test_hot_snapshots_share_one_serialized_completion_retry(tmp_path, state_database, monkeypatch):
    from threading import Event
    worker, _ = worker_and_clock(tmp_path, state_database)
    replacement = EnergyHistoryWorker(worker.settings, worker.service)
    replacement.reuse_pending(worker)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    claim = worker._claim()
    worker._pending_finish = (claim, '2026-10-01T00:00:00', NOW.isoformat(), None)
    entered, release = Event(), Event()
    calls = []
    pool = state_database.pool
    getconn = pool.getconn

    def checkout(*args, **kwargs):
        calls.append(True)
        entered.set()
        assert release.wait(2)
        return getconn(*args, **kwargs)

    monkeypatch.setattr(pool, 'getconn', checkout)
    with ThreadPoolExecutor(max_workers=2) as pool:
        old = pool.submit(worker.flush_pending_finish)
        assert entered.wait(1)
        new = pool.submit(replacement.flush_pending_finish)
        release.set()
        old.result(timeout=2)
        new.result(timeout=2)
    assert len(calls) == 1
    assert worker._pending_finish is replacement._pending_finish is None


def test_sampling_configuration_isolates_persisted_queue(tmp_path, state_database):
    from dataclasses import replace
    from app.modules.energy.periods import EnergyPeriodService

    worker, _ = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    other_service = EnergyPeriodService(
        replace(worker.settings, energy_gas_factor="2"), worker.repository,
        clock=lambda: NOW,
    )
    other = EnergyHistoryWorker(other_service.settings, other_service)
    assert other.source_key != worker.source_key
    assert other._claim() is None


def test_shutdown_before_start_is_safe_and_future_months_not_queued(tmp_path, state_database):
    worker, _ = worker_and_clock(tmp_path, state_database)
    assert not worker.schedule_range(date(2027, 1, 1), date(2027, 2, 1))
    assert worker._claim() is None
    worker.stop()
    assert worker.stop_event.is_set()


def test_live_worker_survives_claim_failure_and_finishes_later_month(tmp_path, state_database, monkeypatch):
    from threading import Event

    worker, _ = worker_and_clock(tmp_path, state_database)
    worker.schedule_range(date(2026, 8, 1), date(2026, 8, 1))
    pool = state_database.pool
    checkout = pool.getconn
    claims = []
    processed = Event()

    def getconn(*args, **kwargs):
        claims.append(True)
        if len(claims) == 1:
            raise OperationalError("temporary database outage")
        return checkout(*args, **kwargs)

    read = worker.service.client.fetch_observed
    def sync(*args, **kwargs):
        worker.stop_event.set()
        processed.set()
        return read(*args, **kwargs)

    monkeypatch.setattr(pool, "getconn", getconn)
    monkeypatch.setattr(worker.service.client, "fetch_observed", sync)
    worker.thread.start()
    try:
        assert processed.wait(3), "a claim error must not kill the background queue"
    finally:
        worker.stop()
    assert not worker.thread.is_alive()
    assert not worker.is_syncing_range(date(2026, 8, 1), date(2026, 8, 31))
