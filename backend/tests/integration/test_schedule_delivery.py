from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime

from app.modules.automation.repository import AutomationRepository
from app.modules.automation.routes import SchedulePayload
from app.modules.reports.repository import MetadataRepository
from app.runtime.application import build_runtime
from tests.site import SHANGHAI, Site

FIRST = "2024-02-29T07:10:00+08:00"
NEXT = "2024-03-01T07:10:00+08:00"
NOW = datetime(2024, 3, 1, 8, tzinfo=SHANGHAI)


def night_schedule(site: Site):
    data = SchedulePayload.model_validate(
        dict(
            device_id="Cutter01",
            name="夜班",
            report_period="custom_time",
            report_type="workshop",
            frequency="daily",
            run_time="07:10",
            query_window=dict(start_day=-1, start_time="17:00", end_day=0, end_time="07:00"),
            recipients=["shift@example.com"],
            message_body="夜班原始正文",
            enabled=True,
        )
    ).model_dump()
    return AutomationRepository(site.db).create_schedule(
        {**data, "next_run_at": FIRST}, user=site.account("scheduler", "admin"), now=FIRST
    )


def test_backlog_reserves_one_original_shift_per_scan_with_its_own_report(site: Site):
    schedule = night_schedule(site)
    with (
        closing(build_runtime(site.deployment, role="automation")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        service = runtime.automation_service
        assert service.process_due_schedules(NOW) == 1
        assert runtime.automation.get_schedule(schedule["schedule_id"])["next_run_at"] == NEXT
        assert service.process_due_schedules(NOW) == 1
        assert service.process_due_schedules(NOW) == 0
    with site.db.connect() as connection:
        runs = connection.execute(
            "SELECT * FROM scheduled_report_runs WHERE schedule_id=%s ORDER BY scheduled_for",
            (schedule["schedule_id"],),
        ).fetchall()
    assert [r["scheduled_for"] for r in runs] == [FIRST, NEXT]
    assert [r["report_date"] for r in runs] == ["2024-02-29", "2024-03-01"]
    assert runs[0]["report_id"] != runs[1]["report_id"]
    metadata = MetadataRepository(site.db, device_id="Cutter01")
    for run in runs:
        assert metadata.get_job(run["report_id"])["report_date"] == run["report_date"]


def test_concurrent_scans_reserve_only_one_run_and_later_edits_do_not_redirect_it(site: Site):
    schedule = night_schedule(site)
    repo = AutomationRepository(site.db)

    def reserve(_):
        return repo.reserve_run(
            schedule,
            scheduled_for=FIRST,
            report_date="2024-02-29",
            trigger_type="scheduled",
            query_start="2024-02-28T17:00:00+08:00",
            query_end="2024-02-29T07:00:00+08:00",
            now=NOW.isoformat(),
            next_run_at=NEXT,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        (saved,) = [run for run in pool.map(reserve, range(2)) if run]
    updated = repo.update_schedule(
        schedule["schedule_id"],
        {
            **schedule,
            "message_body": "新正文",
            "recipients": ["replacement@example.com"],
            "next_run_at": NEXT,
            "query_window": {**schedule["query_window"], "end_time": "00:00"},
        },
        now=NOW.isoformat(),
    )
    assert updated["recipients"] == ["replacement@example.com"]
    run = repo.get_run(saved["run_id"])
    assert run["recipients"] == ["shift@example.com"]
    assert run["message_body"] == "夜班原始正文"
    assert run["query_end"] == "2024-02-29T07:00:00+08:00"
