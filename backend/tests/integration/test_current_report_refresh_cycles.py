import pytest
import json
from datetime import datetime
from threading import Event, Lock
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import httpx
from app.modules.cutting.equipment import summarize_equipment
from app.core.process_lock import FileLock
from app.config import Settings
from app.database.llm_usage import LlmUsageRepository
from app.modules.reports.repository import MetadataRepository
from app.modules.reports.analysis.brief import period_scope
from app.modules.reports.analysis.workshop import build_context as build_workshop_context
from app.modules.reports.analysis.service import ReportAnalysisService
from app.modules.cutting.current_refresh import CurrentReportRefreshWorker
from app.modules.cutting.leadership_refresh import LeadershipRefreshWorker
from app.workers.parallel_analysis import ParallelAnalysisTasks
from app.modules.reports.analysis.llm import llm_capacity


from tests.current_report_refresh_fixtures import TODAY


@pytest.mark.parametrize("limit", [4, 10])
def test_periodic_analysis_can_use_shared_capacity_beyond_background_quota_and_releases_it(state_database, tmp_path, limit):
    settings = SimpleNamespace(data_dir=tmp_path, llm_max_concurrent=limit, llm_queue_timeout_seconds=2)
    entered, release = Event(), Event()
    lock = Lock()
    calls = []
    runner = ParallelAnalysisTasks()
    def analyze():
        with llm_capacity(settings, database=state_database):
            with lock:
                calls.append(1)
                if len(calls) == limit:
                    entered.set()
            assert release.wait(3)
    try:
        for _ in range(limit):
            runner.start(analyze)
        assert entered.wait(1), "fixed-cadence analysis must be able to use the whole shared model pool"
        for index in range(limit):
            assert not FileLock(tmp_path / ".coordination" / f"model-{index}.lock").acquire(blocking=False)
    finally:
        release.set()
        runner.stop()
    for index in range(limit):
        with FileLock(tmp_path / ".coordination" / f"model-{index}.lock"):
            pass
    runner.start(analyze)
    assert len(calls) == limit, "shutdown must reject new scheduled model requests"


@pytest.mark.parametrize("device_id", ["Cutter01", "Cutter02"])
@pytest.mark.parametrize("report_type", ["leadership", "workshop", "equipment"])
def test_unchanged_overlapping_periodic_rounds_each_send_http_and_record_usage(state_database, tmp_path, monkeypatch, device_id, report_type):
    settings = Settings(project_root=tmp_path, device_id=device_id, llm_enabled=True,
                        llm_api_key="test", llm_base_url="http://llm.test", llm_max_concurrent=4)
    metadata = MetadataRepository(state_database, device_id=device_id)
    service = ReportAnalysisService(settings, metadata)
    entered, second_entered, release, completed = Event(), Event(), Event(), Event()
    lock = Lock()
    requests, results = [], []
    analysis_date = TODAY.strftime('%Y-%m') if report_type == 'leadership' else TODAY.isoformat()
    context = build_workshop_context(TODAY.isoformat(), [])
    context['scope'] = period_scope(report_type, analysis_date)

    content = dict(headline="本期生产记录已整理", summary="本期暂无任务。",
                   key_metric_ids=[], findings=[], actions=[])

    def transport(request):
        with lock:
            requests.append(json.loads(request.content))
            number = len(requests)
        if number == 1:
            entered.set()
            assert release.wait(3)
        else:
            second_entered.set()
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9},
        })

    original_client = httpx.Client
    monkeypatch.setattr("app.modules.reports.analysis.llm.httpx.Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(transport), **kwargs))

    def analyze(*args, force=False, **kwargs):
        result = service._analyze(report_type=report_type, report_date=analysis_date,
                                  context=context, force=force, publish_latest=kwargs.get('publish_latest', False))
        with lock:
            results.append(result)
            if len(results) == 2:
                completed.set()

    analysis = SimpleNamespace(analyze_leadership=analyze, analyze_workshop=analyze, analyze_equipment=analyze)
    if report_type == "leadership":
        worker = LeadershipRefreshWorker(settings,
            SimpleNamespace(refresh=lambda *a, **kw: 1, fetch=lambda *a: "same report"), analysis)
        worker._now = lambda: datetime.combine(TODAY, datetime.min.time(), tzinfo=ZoneInfo("Asia/Shanghai"))
        schedule = lambda: worker.refresh(TODAY.replace(day=1), False)
    else:
        worker = CurrentReportRefreshWorker(settings,
            SimpleNamespace(fetch_equipment_data=lambda *a: SimpleNamespace(records=[])),
            SimpleNamespace(workshop_records=lambda *a: (None, [])),
            SimpleNamespace(filter_task_records=lambda rows: rows, get_monthly_range=lambda *a: {"rows": []}), analysis)
        args = (TODAY,) if report_type == "workshop" else (TODAY, {"records": [], "summary": summarize_equipment([]), "units": {}, "energy_notice": ""})
        schedule = lambda: worker._schedule_analysis(report_type, args)
    worker.analysis_thread.start()
    try:
        schedule()
        assert entered.wait(1)
        schedule()
        assert second_entered.wait(1), "a new periodic round must send HTTP before the old round finishes"
        release.set()
        assert completed.wait(1)
    finally:
        release.set()
        worker.stop()
    assert len(requests) == 2
    assert requests[0] == requests[1], "unchanged input must not suppress the next scheduled model call"
    assert all(not result.cached for result in results)
    assert LlmUsageRepository(state_database).summary() == {
        "call_count": 2, "metered_count": 2, "total_tokens": 18,
    }
    cached = service._analyze(report_type=report_type, report_date=analysis_date, context=context, force=False)
    assert cached.cached
    assert len(requests) == 2, "ordinary page reads must reuse the refreshed result"
    assert service.latest_default_analysis(report_type, TODAY) is not None


@pytest.mark.parametrize("kind", ["current", "leadership"])
def test_refresh_schedule_starts_new_round_at_300_seconds(kind, monkeypatch, state_database):
    from tests.line_fixtures import cutting_settings, source_client
    from app.modules.cutting.service import QueryService
    from app.modules.cutting.leadership import LeadershipReportService
    from app.modules.cutting.pipeline import ReportPipeline
    from app.modules.cutting.leadership_snapshots import LeadershipSnapshotRepository
    settings = cutting_settings(data_source_mode='sqlserver', report_background_refresh_seconds=300,
                                leadership_report_reconcile_hour=2, llm_enabled=False)
    tick = [0.0]
    rounds = []
    if kind == "current":
        client = source_client(settings)
        first_read = True

        def read(*args):
            nonlocal first_read
            if first_read:
                first_read = False
                rounds.append(tick[0])
                tick[0] += 7  # Data preparation consumes part of the interval.
            return []

        def wait(delay):
            nonlocal first_read
            first_read = True
            tick[0] += delay

        monkeypatch.setattr(client, 'fetch_all', read)
        monkeypatch.setattr(client, 'fetch_result_sets', lambda *_: [[], []])
        pipeline = ReportPipeline(settings, MetadataRepository(state_database, device_id=settings.device_id),
                                  query_service=QueryService(settings, client=client))
        worker = CurrentReportRefreshWorker(settings, pipeline.query_service, pipeline.range_service,
                                            pipeline.energy_period_service, pipeline.analysis_service)
        monkeypatch.setattr("app.modules.cutting.current_refresh.monotonic", lambda: tick[0])
        worker.stop_event = SimpleNamespace(is_set=lambda: tick[0] >= 600, wait=wait)
        worker._run_loop()
    else:
        worker = LeadershipRefreshWorker(settings, LeadershipReportService(settings, snapshots=LeadershipSnapshotRepository(state_database)))
        worker._now = lambda: datetime.combine(TODAY, datetime.min.time(), tzinfo=ZoneInfo("Asia/Shanghai"))
        worker._last_reconcile_date = TODAY
        monkeypatch.setattr("app.modules.cutting.leadership_refresh.monotonic", lambda: tick[0])
        for tick[0] in (0.0, 299.0, 300.0):
            worker._schedule_periodic_work()
            task = worker._claim()
            if task:
                assert task == (TODAY.replace(day=1), False)
                rounds.append(tick[0])
                worker._running.discard(task[0])
    assert rounds == [0.0, 300.0]


@pytest.mark.parametrize("daily_failure", [False, True], ids=["normal", "daily-energy-failure"])
def test_current_reports_force_model_analysis_each_round_without_a_browser(daily_failure) -> None:
    calls = []

    class Query:
        def latest_production_date(self, day, *, force=False):
            return day

        def fetch_workshop_data(self, filters, *, force=False):
            calls.append(("workshop_query", filters.report_date, force))

        def fetch_equipment_data(self, filters, *, force=False):
            calls.append(("equipment_query", filters.report_date, force))
            return SimpleNamespace(records=[])

    class Energy:
        def get_task_day(self, selected, records, *, force=False):
            calls.append(("task_energy", selected, force))
            return {
                "report_date": selected.isoformat(), "records": [],
                "summary": summarize_equipment([]), "units": {}, "energy_notice": "",
            }

        def get_day(self, selected, *, force=False):
            calls.append(("energy_day", selected, force))
            if daily_failure:
                raise RuntimeError("meter unavailable")

        def get_monthly_range(self, start, end):
            return {"rows": []}

        def filter_task_records(self, records):
            return records

    class Analysis:
        def analyze_workshop(self, report_date, records, **kwargs):
            assert kwargs['publish_latest']
            calls.append(("workshop_analysis", report_date, kwargs["force"]))

        def analyze_equipment(self, report_date, records, **kwargs):
            assert kwargs['publish_latest']
            calls.append(("equipment_analysis", report_date, kwargs["force"]))

    worker = CurrentReportRefreshWorker(
        SimpleNamespace(llm_enabled=True, effective_data_source_mode="sqlserver"),
        Query(), SimpleNamespace(workshop_records=lambda *_: (None, [])), Energy(), Analysis(),
    )
    worker.run_once(TODAY)
    worker.run_once(TODAY)

    assert calls.count(("workshop_query", TODAY, True)) == 2
    assert calls.count(("equipment_query", TODAY, True)) == 2
    assert calls.count(("task_energy", TODAY, True)) == 2
    assert calls.count(("energy_day", TODAY, True)) == 2
    assert not any("analysis" in call[0] for call in calls)
    assert [kind for kind, _args in worker._analysis_pending] == ["workshop", "equipment"] * 2
    for kind, args in worker._analysis_pending:
        getattr(worker, f"analyze_{kind}")(*args)
    assert calls.count(("workshop_analysis", TODAY.isoformat(), True)) == 2
    assert calls.count(("equipment_analysis", TODAY.isoformat(), True)) == 2


def test_leadership_refresh_schedules_current_month_analysis_if_unchanged() -> None:
    calls = []
    month = TODAY.replace(day=1)

    def refresh(selected, *, bootstrap=False):
        calls.append((selected, bootstrap))
        return 1

    worker = LeadershipRefreshWorker(
        SimpleNamespace(llm_enabled=True), SimpleNamespace(refresh=refresh),
        SimpleNamespace(analyze_leadership=lambda *a, **kw: pytest.fail("analysis ran synchronously")),
    )
    worker._now = lambda: datetime(2026, 9, 28, tzinfo=ZoneInfo("Asia/Shanghai"))
    worker.refresh(month, False)
    worker.refresh(month, False)

    assert calls == [(month, False)] * 2
    assert list(worker._analysis_pending) == [month, month]
