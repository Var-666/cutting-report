from __future__ import annotations

from datetime import datetime

from app.modules.alarms.repository import AlarmRepository
from tests.alarm_fixtures import TZ, alarm
from tests.line_fixtures import as_line_services, cutting_settings
from tests.runtime_factories import make_device_runtime
from tests.web_fixtures import embedded_app, replace_database_services, request_for


def test_incident_page_excludes_alarms_before_start_and_keeps_full_counts(state_database, tmp_path) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    cutoff = "2026-09-29 00:00:00"
    now = datetime(2026, 9, 29, 10, 0, tzinfo=TZ)
    repository.ingest(
        [alarm(1, start_time="2026-09-28 23:59:59", alarm_code=1)],
        now=now,
        cursor=1,
        debounce_minutes=10,
    )
    repository.ingest(
        [
            alarm(
                source_id,
                start_time=f"2026-09-29 09:{source_id:02d}:00",
                alarm_code=source_id,
                description="急停" if source_id == 2 else "切割头高度异常",
            )
            for source_id in range(2, 19)
        ],
        now=now,
        cursor=18,
        debounce_minutes=10,
        monitor_start_at=cutoff,
    )

    first_page = repository.page_incidents(
        monitor_start_at=cutoff,
        status=None,
        severity=None,
        page=1,
        page_size=5,
    )
    critical_page = repository.page_incidents(
        monitor_start_at=cutoff,
        status=None,
        severity="critical",
        page=1,
        page_size=5,
    )

    assert len(first_page["items"]) == 5
    assert first_page["total"] == 17
    assert first_page["all_total"] == 17
    assert first_page["page_count"] == 4
    assert first_page["open_count"] == 17
    assert first_page["severity_counts"] == {
        "critical": 1,
        "high": 16,
        "warning": 0,
    }
    assert critical_page["total"] == 1
    assert critical_page["all_total"] == 17


def test_incident_page_exposes_report_state_without_a_recent_report_limit(state_database, tmp_path) -> None:
    from app.modules.alarms import routes as alarm_api

    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    cutoff = "2026-09-29 00:00:00"
    now = datetime(2026, 10, 7, 9, 0, tzinfo=TZ)
    repository.ingest(
        [alarm(index, start_time="2026-10-07 08:00:00", alarm_code=index) for index in range(1, 7)],
        now=now, cursor=6, debounce_minutes=10,
    )
    incidents = {item["alarm_code"]: item for item in repository.list_incidents(None)}
    for code, report_id in [("1", "old-completed"), ("2", "generating"), ("3", "legacy-failed"), ("4", "no-file")]:
        repository.reports.reserve_report(
            proposed_report_id=report_id, emission_key=report_id, machine_no="Cutter01",
            incident_ids=[incidents[code]["incident_id"]], now="2026-10-01T09:00:00+08:00",
        )
    repository.reports.complete_report(
        "old-completed", analysis={"summary": "older report"},
        html_relative_path="alarms/old.html", pdf_relative_path="alarms/old.pdf",
        pdf_filename="old.pdf", file_size=100, sha256="sha", model_status="model",
        completed_at="2026-10-01T09:01:00+08:00",
    )
    with repository.connect() as connection:
        # Cover legacy/inconsistent associations without changing failure recovery.
        connection.execute("UPDATE alarm_reports SET status = 'failed', error_message = %s WHERE report_id = 'legacy-failed'",
                           ("Client error '429 Too Many Requests' for url 'https://provider.invalid/chat/completions'",))
        connection.execute("UPDATE alarm_reports SET status = 'completed' WHERE report_id = 'no-file'")
        connection.execute("UPDATE alarm_incidents SET pdf_report_id = 'missing' WHERE incident_id = %s", (incidents["5"]["incident_id"],))
    for index in range(51):
        repository.reports.reserve_report(
            proposed_report_id=f"new-{index}", emission_key=f"new-{index}", machine_no="Cutter01",
            incident_ids=[f"other-{index}"], now=f"2026-10-07T08:{index:02d}:00+08:00",
        )
    assert "old-completed" not in {item["report_id"] for item in repository.reports.list_reports(50)}
    settings = cutting_settings(alarm_monitor_start_at=cutoff)
    app = embedded_app(settings)
    runtime = make_device_runtime(alarm_repository=repository, settings=settings)
    replace_database_services(app, lines=as_line_services({"Cutter01": runtime}))
    request = request_for(app, params={"device_id": "Cutter01"})
    result = alarm_api.page_alarm_incidents(request, page=1, page_size=15)["data"]
    by_code = {item["alarm_code"]: item for item in result["items"]}
    assert result["total"] == result["all_total"] == result["open_count"] == 6
    assert by_code["1"]["report_status"] == "completed"
    assert by_code["1"]["report_view_url"] == "/api/v1/alarms/reports/old-completed/view?device_id=Cutter01"
    assert by_code["1"]["status"] == "open", "report completion cannot resolve the equipment alarm"
    assert by_code["2"]["report_status"] == "generating"
    assert by_code["3"]["report_status"] == "failed"
    assert by_code["3"]["report_error_message"] == "模型接口限流"
    assert by_code["4"]["report_status"] == "completed"
    assert by_code["5"]["report_status"] is None
    assert by_code["5"]["pdf_report_id"] == "missing"
    assert by_code["6"]["pdf_report_id"] is None
    assert all(by_code[code]["report_view_url"] is None for code in ["2", "3", "4", "5", "6"])
    assert all("report_has_html" not in item for item in result["items"])
    for reports in (alarm_api.list_alarm_reports(request, limit=100)["data"],
                    alarm_api.page_alarm_reports(request, page=1, page_size=100)["data"]["items"]):
        legacy = next(report for report in reports if report["report_id"] == "legacy-failed")
        assert legacy["error_message"] == "模型接口限流"
        assert "download_url" not in legacy and "view_url" not in legacy


def test_alarm_report_page_returns_ten_items_and_full_counts(state_database, tmp_path) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    for index in range(23):
        report_id = f"report-{index:02d}"
        created_at = f"2026-10-06T08:{index:02d}:00+08:00"
        repository.reports.reserve_report(
            proposed_report_id=report_id,
            emission_key=f"emission-{index:02d}",
            machine_no="Cutter01",
            incident_ids=[f"incident-{index:02d}"],
            now=created_at,
        )
        if index % 2 == 0:
            repository.reports.complete_report(
                report_id,
                analysis={"summary": f"report {index}"},
                html_relative_path=f"alarms/{report_id}.html",
                pdf_relative_path=f"alarms/{report_id}.pdf",
                pdf_filename=f"{report_id}.pdf",
                file_size=100,
                sha256=f"sha-{index}",
                model_status="completed",
                completed_at=created_at,
            )

    second_page = repository.reports.page_reports(
        monitor_start_at=None,
        page=2,
        page_size=10,
    )
    last_page = repository.reports.page_reports(
        monitor_start_at=None,
        page=99,
        page_size=10,
    )

    assert second_page["total"] == 23
    assert second_page["completed_count"] == 12
    assert second_page["page_count"] == 3
    assert second_page["page"] == 2
    assert len(second_page["items"]) == 10
    assert second_page["items"][0]["report_id"] == "report-12"
    assert second_page["items"][-1]["report_id"] == "report-03"
    assert last_page["page"] == 3
    assert len(last_page["items"]) == 3
