from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from threading import Event, Lock
import pytest
from app.models.domain import ReportFilter


from tests.cutting_query_cache_fixtures import CACHE_KINDS
from tests.cutting_query_cache_fixtures import cache_rows
from tests.cutting_query_cache_fixtures import _service


@pytest.mark.parametrize("kind", CACHE_KINDS)
def test_query_cache_expiry_and_force_refresh_keep_the_latest_result(tmp_path, monkeypatch, kind):
    service = _service(tmp_path)
    clock = [1000.0]
    monkeypatch.setattr("app.modules.cutting.service.monotonic", lambda: clock[0])
    monkeypatch.setattr("app.modules.reports.query_cache.monotonic", lambda: clock[0])
    calls = []

    def load(sql, parameters):
        calls.append(parameters)
        return cache_rows(parameters, len(calls))

    monkeypatch.setattr(service.repository.client, "fetch_all", load)
    read = getattr(service, f"fetch_{kind}_data")
    filters = ReportFilter(report_date=date(2026, 8, 25))
    first = read(filters)
    clock[0] += 299
    assert read(filters) == first
    clock[0] += 1
    expired = read(filters)
    assert expired != first
    clock[0] += 1
    refreshed = read(filters, force=True)
    assert refreshed != expired
    assert read(filters) == refreshed
    assert len(calls) == 3


@pytest.mark.parametrize("kind", CACHE_KINDS)
def test_zero_ttl_keeps_queries_uncached(tmp_path, monkeypatch, kind):
    service = _service(tmp_path)
    service.settings = replace(service.settings, report_data_cache_seconds=0)
    calls = []

    def load(sql, parameters):
        calls.append(parameters)
        return cache_rows(parameters, len(calls))

    monkeypatch.setattr(service.repository.client, "fetch_all", load)
    read = getattr(service, f"fetch_{kind}_data")
    filters = ReportFilter(report_date=date(2026, 8, 25))
    assert read(filters) is not read(filters)
    assert len(calls) == 2
    cache = service._equipment_cache if kind == "equipment" else service._bundle_cache
    assert cache._entries == {}


@pytest.mark.parametrize("kind", CACHE_KINDS)
def test_cache_keys_isolate_date_ranges_projects_and_ships(tmp_path, monkeypatch, kind):
    service = _service(tmp_path)
    calls = []

    def load(sql, parameters):
        calls.append(parameters)
        return cache_rows(parameters, len(calls))

    monkeypatch.setattr(service.repository.client, "fetch_all", load)
    read = getattr(service, f"fetch_{kind}_data")
    day = date(2026, 8, 25)
    filters = [ReportFilter(report_date=day),
               ReportFilter(report_date=day, project_code="P001"),
               ReportFilter(report_date=day, ship_no="S001"),
               ReportFilter(report_date=day, period_start=day, period_end=day + timedelta(days=1))]
    results = [read(item) for item in filters]
    assert len({id(result) for result in results}) == len(filters)
    for item, result in zip(filters, results):
        assert read(replace(item)) == result
    assert len(calls) == len(filters)


@pytest.mark.parametrize("kind", CACHE_KINDS)
@pytest.mark.parametrize("force_waiter", [False, True])
def test_concurrent_reads_share_the_query_already_started(tmp_path, monkeypatch, kind, force_waiter):
    service = _service(tmp_path)
    entered, release, waiting = Event(), Event(), Event()
    calls = []
    filters = ReportFilter(report_date=date(2026, 8, 25))
    cache = service._equipment_cache if kind == "equipment" else service._bundle_cache
    key = service._cache_key(kind, filters)
    index = hash(key) % len(cache._query_locks)
    original_lock = cache._query_locks[index]

    class ObservedLock:
        """Start completion only once both requests have reached the query gate."""
        attempts = 0
        guard = Lock()

        def __enter__(self):
            with self.guard:
                self.attempts += 1
                if self.attempts == 2:
                    waiting.set()
            original_lock.acquire()

        def __exit__(self, *args):
            original_lock.release()

    cache._query_locks[index] = ObservedLock()

    def load(sql, parameters):
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return cache_rows(parameters, len(calls))

    monkeypatch.setattr(service.repository.client, "fetch_all", load)
    read = getattr(service, f"fetch_{kind}_data")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(read, filters)
        try:
            assert entered.wait(2)
            second = pool.submit(read, filters, force=force_waiter)
            assert waiting.wait(2)
        finally:
            release.set()
        result = first.result(timeout=2)
        assert second.result(timeout=2) == result
    assert len(calls) == 1
    assert read(filters, force=True) != result  # a later explicit refresh still runs
    assert len(calls) == 2


@pytest.mark.parametrize("kind", CACHE_KINDS)
def test_failed_refresh_does_not_replace_good_data_and_can_retry(tmp_path, monkeypatch, kind):
    service = _service(tmp_path)
    calls = []

    def load(sql, parameters):
        calls.append(len(calls) + 1)
        if len(calls) == 2:
            raise OSError("temporary query failure")
        return cache_rows(parameters, len(calls))

    monkeypatch.setattr(service.repository.client, "fetch_all", load)
    read = getattr(service, f"fetch_{kind}_data")
    filters = ReportFilter(report_date=date(2026, 8, 25))
    first = read(filters)
    with pytest.raises(OSError, match="temporary query failure"):
        read(filters, force=True)
    assert read(filters) == first
    refreshed = read(filters, force=True)
    assert refreshed != first
    assert read(filters) == refreshed
    assert len(calls) == 3


def test_equipment_and_bundle_caches_keep_independent_capacities(tmp_path, monkeypatch):
    service = _service(tmp_path)
    monkeypatch.setattr(service.repository.client, "fetch_all", lambda sql, params: cache_rows(params, 1))
    filters = ReportFilter(report_date=date(2026, 8, 25))
    summary = service.fetch_summary_data(filters)
    workshop = service.fetch_workshop_data(filters)
    for offset in range(140):
        service.fetch_equipment_data(ReportFilter(report_date=date(2025, 1, 1) + timedelta(days=offset)))
    assert len(service._equipment_cache._entries) == 128
    assert len(service._equipment_cache._query_locks) == 32
    assert service.fetch_summary_data(filters) == summary
    assert service.fetch_workshop_data(filters) == workshop
    assert len(service._bundle_cache._entries) == 2
    for offset in range(140):
        service.fetch_summary_data(ReportFilter(report_date=date(2025, 1, 1) + timedelta(days=offset)))
    assert len(service._bundle_cache._entries) == 128
    assert len(service._bundle_cache._query_locks) == 32
