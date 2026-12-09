import pytest
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from app.modules.cutting.current_refresh import CurrentReportRefreshWorker
from app.modules.cutting.leadership_refresh import LeadershipRefreshWorker
from app.modules.alarms.worker import AlarmWorker
from app.modules.reports.analysis.llm import _LlmCapacity, llm_capacity


from tests.current_report_refresh_fixtures import TODAY


def test_automatic_report_and_alarm_consumers_use_background_capacity_then_restore_foreground(state_database, tmp_path, monkeypatch):
    class Capacity(_LlmCapacity):
        def acquire(self, settings, *, background):
            calls.append(background)
            return super().acquire(settings, background=background)

    calls = []
    monkeypatch.setattr('app.modules.reports.analysis.llm._LLM_CAPACITY', Capacity())
    settings = SimpleNamespace(data_dir=tmp_path, llm_enabled=True, llm_max_concurrent=4, llm_queue_timeout_seconds=1,
                               timezone='Asia/Shanghai', alarm_monitor_interval_seconds=300)

    def analyze(*args, **kwargs):
        with llm_capacity(settings, database=state_database):
            pass

    current = CurrentReportRefreshWorker(settings, SimpleNamespace(latest_production_date=lambda *a, **k: TODAY),
                                         None, None, None)
    monkeypatch.setattr(current, '_refresh_workshop', analyze)
    monkeypatch.setattr(current, '_refresh_equipment', analyze)
    current.run_once(TODAY)

    leadership = LeadershipRefreshWorker(settings, SimpleNamespace(refresh=lambda *a, **k: 1, fetch=lambda *a: 'report'),
                                         SimpleNamespace(analyze_leadership=analyze))
    leadership._now = lambda: datetime(2026, 9, 28, tzinfo=ZoneInfo('Asia/Shanghai'))
    leadership._refresh(TODAY.replace(day=1), False)

    alarm = AlarmWorker(settings, None)

    def synchronize(*args):
        analyze()
        alarm.stop_event.set()

    alarm.service = SimpleNamespace(run_once=synchronize)
    alarm._run_loop()
    analyze()
    assert list(leadership._analysis_pending) == [TODAY.replace(day=1)]
    assert calls == [True, True, True, False]


def test_slow_leadership_analysis_does_not_delay_or_merge_later_rounds():
    from threading import Event
    entered, release, updated = Event(), Event(), Event()
    calls = []
    revision = [0]

    class Source:
        def refresh(self, month, *, bootstrap=False):
            revision[0] += 1
            return 1
        def fetch(self, month):
            return revision[0]

    class Analysis:
        def analyze_leadership(self, report, *, force=False, publish_latest=False):
            assert publish_latest
            assert force
            calls.append(report)
            if len(calls) == 1:
                entered.set()
                assert release.wait(3)
            elif len(calls) == 6:
                updated.set()

    worker = LeadershipRefreshWorker(SimpleNamespace(llm_enabled=True), Source(), Analysis())
    worker._now = lambda: datetime(2026, 9, 28, tzinfo=ZoneInfo('Asia/Shanghai'))
    worker.analysis_thread.start()
    try:
        worker._refresh(TODAY.replace(day=1), False)
        assert entered.wait(1)
        for _ in range(5):
            worker._refresh(TODAY.replace(day=1), False)
        assert revision[0] == 6
        assert updated.wait(1)
        assert len(calls) == 6, "all later rounds must start while the first is blocked"
    finally:
        release.set()
        worker.stop()
    assert len(calls) == 6
    assert not worker.analysis_thread.is_alive()


@pytest.mark.parametrize("blocked_type", ["workshop", "equipment"])
def test_current_slow_analysis_preserves_every_round_and_its_equipment_inputs(state_database, monkeypatch, blocked_type):
    from threading import Event
    entered, release, completed = Event(), Event(), Event()
    revisions = {"workshop": 0, "equipment": 0, "energy": 0}
    calls = []

    class Query:
        def latest_production_date(self, today, *, force=False): return today
        def fetch_workshop_data(self, filters, *, force=False):
            assert force
            revisions["workshop"] += 1
        def fetch_equipment_data(self, filters, *, force=False):
            assert force
            revisions["equipment"] += 1
            return SimpleNamespace(records=[revisions["equipment"]])

    class Energy:
        def get_task_day(self, day, records, *, force=False):
            assert force
            return {"revision": records[0]}
        def get_day(self, day, *, force=False):
            assert force
            revisions["energy"] += 1

    worker = CurrentReportRefreshWorker(SimpleNamespace(llm_enabled=True), Query(), None, Energy(), None)

    def workshop(day):
        analyze("workshop", day)
    def equipment(day, records, snapshot):
        assert records[0] == snapshot["revision"]
        analyze("equipment", day, records[0])
    def analyze(kind, day, revision=None):
        calls.append((kind, day, revision))
        if kind == blocked_type and not entered.is_set():
            entered.set()
            assert release.wait(3)
        if len(calls) == 12:
            completed.set()

    monkeypatch.setattr(worker, "_analyze_workshop", workshop)
    monkeypatch.setattr(worker, "_analyze_equipment", equipment)
    worker.run_once(TODAY)
    worker.analysis_thread.start()
    try:
        assert entered.wait(1)
        latest = date(2026, 9, 29)
        for _ in range(5):
            worker.run_once(latest)
        assert revisions == {"workshop": 6, "equipment": 6, "energy": 6}
        assert completed.wait(1)
        assert len(calls) == 12, "later rounds must start before the blocked analysis finishes"
    finally:
        release.set()
        worker.stop()
    assert ("equipment", latest, 6) in calls
    assert ("workshop", latest, None) in calls
    assert sorted(revision for kind, _day, revision in calls if kind == "equipment") == list(range(1, 7))
    assert not worker._analysis_pending
    assert not worker.analysis_thread.is_alive()


def test_current_analysis_failure_does_not_skip_other_type_or_later_work(monkeypatch):
    from threading import Event
    equipment_done, recovered = Event(), Event()
    worker = CurrentReportRefreshWorker(SimpleNamespace(llm_enabled=True), None, None, None, None)
    calls = []
    def workshop(day):
        calls.append(day)
        if len(calls) == 1:
            raise RuntimeError("model unavailable")
        recovered.set()
    monkeypatch.setattr(worker, "_analyze_workshop", workshop)
    monkeypatch.setattr(worker, "_analyze_equipment", lambda *args: equipment_done.set())
    worker._schedule_analysis("workshop", (TODAY,))
    worker._schedule_analysis("equipment", (TODAY, [], {}))
    worker.analysis_thread.start()
    try:
        assert equipment_done.wait(1)
        worker._schedule_analysis("workshop", (TODAY,))
        assert recovered.wait(1)
    finally:
        worker.stop()
    assert not worker.analysis_thread.is_alive()


@pytest.mark.parametrize("mode, llm_enabled", [("demo", True), ("sqlserver", False)])
def test_current_disabled_modes_do_not_start_unneeded_analysis(monkeypatch, mode, llm_enabled):
    settings = SimpleNamespace(effective_data_source_mode=mode, llm_enabled=llm_enabled)
    worker = CurrentReportRefreshWorker(settings, None, None, None, None)
    if mode == "demo":
        worker.start()
        assert not worker.thread.is_alive()
        assert not worker.analysis_thread.is_alive()
    else:
        worker._schedule_analysis("workshop", (TODAY,))
        assert not worker._analysis_pending
    worker.stop()
    worker._schedule_analysis("workshop", (TODAY,))
    assert not worker._analysis_pending
