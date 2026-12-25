from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from shutil import copyfile
from unittest.mock import patch

import pypdfium2 as pdfium
import pytest
from playwright.sync_api import sync_playwright
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.automation.delivery import DeliveryService
from app.modules.automation.email import EmailService
from app.modules.automation.runtime import StaticAutomationSettings
from app.modules.automation.repository import AutomationRepository, RunPreviewChanged
from app.modules.automation.routes import SchedulePayload
from app.modules.reports.pdf import PdfService
from app.modules.reports.repository import MetadataRepository
from app.runtime.application import build_runtime
from app.workers.report_worker import ReportWorker
from tests.e2e_server import workshop_model
from tests.site import PASSWORD, ROOT, SHANGHAI, Site, isolated_site
from tests.welding_source import welding_source

FIRST = "2024-02-29T07:10:00+08:00"
NEXT = "2024-03-01T07:10:00+08:00"
NOW = datetime(2024, 3, 1, 8, tzinfo=SHANGHAI)


def night_schedule(site: Site, *, layout: str = "standard"):
    data = SchedulePayload.model_validate(
        dict(
            device_id="Cutter01",
            name="夜班",
            report_period="custom_time",
            report_type="workshop",
            frequency="daily",
            run_time="07:10",
            query_window=dict(start_day=-1, start_time="17:00", end_day=0, end_time="07:00", layout=layout),
            recipients=["shift@example.com"],
            message_body="夜班原始正文",
            enabled=True,
        )
    ).model_dump()
    return AutomationRepository(site.db).create_schedule(
        {**data, "next_run_at": FIRST}, user=site.account("scheduler", "admin"), now=FIRST
    )


def test_paused_schedule_preview_is_read_only_and_rechecks_recipients(site: Site):
    schedule = night_schedule(site)
    url = f"/api/v1/automation/schedules/{schedule['schedule_id']}"
    with TestClient(create_app(site.deployment)) as client:
        assert client.get(f"{url}/run-preview").status_code == 401
        client.post("/api/v1/auth/login", json={"username": "scheduler", "password": PASSWORD}).raise_for_status()
        client.patch(url, json={"enabled": False}).raise_for_status()
        first = client.get(f"{url}/run-preview").json()["data"]
        assert first["recipients"] == ["shift@example.com"]
        assert first["enabled"] is False and "Cutter01" in first["device_ids"]
        assert "report_scope" not in first
        recipients = ["shift@example.com", "second@example.com"]
        payload = SchedulePayload.model_validate({**schedule, "enabled": False, "recipients": recipients})
        client.put(url, json=payload.model_dump()).raise_for_status()
        assert client.post(f"{url}/run", json={"revision": first["revision"]}).status_code == 409
        preview = client.get(f"{url}/run-preview").json()["data"]
        repo = AutomationRepository(site.db)
        assert repo.list_schedules()[0]["run_count"] == 0
        response = client.post(f"{url}/run", json={"revision": preview["revision"]})
        assert response.status_code == 202
        run = response.json()["data"]
        assert run["recipients"] == preview["recipients"] == recipients
        assert run["query_start"] == preview["query_start"] and run["query_end"] == preview["query_end"]
        assert repo.get_schedule(schedule["schedule_id"])["enabled"] is False
        assert repo.list_schedules()[0]["run_count"] == 1


def test_manual_preview_must_be_renewed_at_shift_cutoff(site: Site):
    schedule_id = night_schedule(site)["schedule_id"]
    with (
        closing(build_runtime(site.deployment, role="automation")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        service = runtime.automation_service
        cutoff = NOW.replace(hour=7)
        before = service.preview_run(schedule_id, cutoff - timedelta(seconds=1))
        assert before.query_end == "2024-02-29T07:00:00+08:00"
        with pytest.raises(RunPreviewChanged):
            service.run_now(schedule_id, cutoff, revision=before.revision)
        current = service.preview_run(schedule_id, cutoff)
        assert current.query_start == "2024-02-29T17:00:00+08:00"
        assert current.query_end == "2024-03-01T07:00:00+08:00"
        assert runtime.automation.list_schedules()[0]["run_count"] == 0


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


def test_scheduled_daily_report_syncs_the_selected_machine_and_preserves_its_creator(site: Site):
    payload = SchedulePayload.model_validate(dict(
        device_id="Cutter01", name="车间日报", report_type="workshop",
        report_period="previous_day", recipients=["manager@example.com"],
    )).model_dump()
    user = site.account("planner", "admin")
    with (
        closing(build_runtime(site.deployment, role="automation")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        schedule = runtime.automation.create_schedule({**payload, "next_run_at": NEXT}, user=user, now=FIRST)
        service = runtime.automation_service
        run = service.run_now(schedule["schedule_id"], NOW)
        assert service.reconcile_runs(NOW) == 1
        device = runtime.database_runtime.current_context.lines["Cutter01"].cutting()
        daily = device.workshop.get_daily_report("2024-02-29")
        assert daily["scope_machine_no"] == device.settings.report_machine_no
        assert daily["generated_by_id"] == user["user_id"]
        assert daily["item_count"] > 0
        report_id = runtime.automation.get_run(run["run_id"])["report_id"]
        assert service.requires_current_analysis(report_id)
        assert not service.requires_current_analysis("unrelated")


def test_production_report_waits_for_counter_then_sends_statistics_after_two_analysis_failures(tmp_path: Path):
    end = NOW.replace(hour=7)
    with (
        welding_source() as source,
        isolated_site(tmp_path, source) as site,
        closing(build_runtime(site.deployment, role="worker")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        site.settings.echarts_vendor_path.parent.mkdir(exist_ok=True)
        copyfile(ROOT / "vendor/echarts.min.js", site.settings.echarts_vendor_path)
        schedule = night_schedule(site, layout="production")
        service = runtime.automation_service
        run = service.run_now(schedule["schedule_id"], end)
        assert service.reconcile_runs(end + timedelta(seconds=10)) == 0
        assert runtime.automation.get_run(run["run_id"])["report_id"] is None
        assert service.reconcile_runs(end + timedelta(seconds=11)) == 1
        job = runtime.metadata.claim_next_job(NOW.isoformat())
        assert job["report_id"] == runtime.automation.get_run(run["run_id"])["report_id"]
        lines = runtime.database_runtime.current_context.lines
        worker = ReportWorker(
            site.settings, runtime.metadata, automation_service=service,
            pipelines={k: line.pipeline for k, line in lines.items() if line.pipeline is not None},
            welding_services=lambda: {"welding": lines["welding"].service},
        )
        worker._process_report(job, SHANGHAI)
        saved = runtime.metadata.get_job(job["report_id"])
        assert (saved["status"], saved["ai_status"], saved["error_code"]) == (
            "pending", "waiting", "ANALYSIS_WAITING"
        )
        assert saved["relative_path"] is None
        assert runtime.automation.deliveries.delivery_for_report(job["report_id"]) is None
        for attempts in (1, 2):
            with runtime.metadata.connect() as connection:
                connection.execute("UPDATE report_jobs SET analysis_next_attempt=0 WHERE report_id=%s",
                                   (job["report_id"],))
            retry = runtime.metadata.claim_next_job(NOW.isoformat())
            assert retry["analysis_attempts"] == attempts
            worker._process_report(retry, SHANGHAI)
        saved = runtime.metadata.get_job(job["report_id"])
        assert (saved["status"], saved["ai_status"]) == ("completed", "statistics_only"), saved["error_message"]
        html = (site.settings.reports_dir / saved["relative_path"]).read_text()
        assert "智能分析暂不可用" in html and "生产综合报表" in html
        assert runtime.automation.deliveries.delivery_for_report(job["report_id"])["status"] == "pending"


@pytest.mark.parametrize("kind,calendar_day", [
    ("workshop", False), ("workshop", True), ("leadership", False), ("equipment", False), ("comprehensive", False),
])
def test_scheduled_report_archives_html_before_queueing_delivery(tmp_path: Path, kind: str, calendar_day: bool):
    with (
        workshop_model() as port,
        isolated_site(tmp_path, model_port=port) as site,
        closing(build_runtime(site.deployment, role="worker")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        site.settings.echarts_vendor_path.parent.mkdir(exist_ok=True)
        copyfile(ROOT / "vendor/echarts.min.js", site.settings.echarts_vendor_path)
        if kind == "comprehensive":
            schedule = night_schedule(site)
        else:
            payload = SchedulePayload.model_validate(dict(
                device_id="Cutter01", name="生产报表", report_type=kind, max_attempts=1,
                report_period="custom_time" if calendar_day else "previous_month" if kind == "leadership" else "previous_day",
                query_window=dict(start_day=-1, start_time="00:00", end_day=0, end_time="00:00") if calendar_day else None,
                recipients=["manager@example.com"],
            )).model_dump()
            schedule = runtime.automation.create_schedule(
                {**payload, "next_run_at": NEXT}, user=site.account("planner", "admin"), now=FIRST
            )
        service = runtime.automation_service
        run = service.run_now(schedule["schedule_id"], NOW)
        assert service.reconcile_runs(NOW) == 1
        job = runtime.metadata.claim_next_job(NOW.isoformat())
        assert runtime.automation.deliveries.delivery_for_report(job["report_id"]) is None
        lines = runtime.database_runtime.current_context.lines
        worker = ReportWorker(
            site.settings, runtime.metadata, automation_service=service,
            pipelines={k: line.pipeline for k, line in lines.items() if line.pipeline is not None},
        )
        worker._process_report(job, SHANGHAI)
        saved = runtime.metadata.get_job(job["report_id"])
        assert saved["status"] == "completed", saved["error_message"]
        assert saved["ai_status"] == "success"
        html = site.settings.reports_dir / saved["relative_path"]
        assert html.stat().st_size == saved["file_size"] > 0
        assert saved["report_type"] == ("workshop" if kind == "comprehensive" else kind)
        assert ("生产综合报表" in html.read_text()) is (kind == "comprehensive" or calendar_day)
        delivery = runtime.automation.deliveries.delivery_for_report(job["report_id"])
        assert delivery["run_id"] == run["run_id"]

        if kind == "workshop":
            settings = replace(site.settings, smtp_host="relay.invalid", smtp_enabled=True, smtp_from_email="bot@example.org",
                               smtp_username="", smtp_use_ssl=False, smtp_use_tls=False)
            outbox = runtime.automation.deliveries
            sender = DeliveryService(settings, outbox, EmailService(settings), StaticAutomationSettings(settings))
            original = html.read_bytes()
            html.unlink()
            with patch("smtplib.SMTP") as smtp:
                relay = smtp.return_value.__enter__.return_value
                relay.send_message.return_value = {}
                assert sender.process_next_email(datetime.now(SHANGHAI))
                smtp.assert_not_called()
                failed = outbox.delivery_for_report(job["report_id"])
                assert failed["status"] == "failed" and failed["attempt_count"] == 1
                assert runtime.metadata.claim_next_job(NOW.isoformat()) is None
                html.write_bytes(original)
                assert outbox.retry_delivery(delivery["delivery_id"], now=datetime.now(SHANGHAI).isoformat(timespec="seconds"))
                assert sender.process_next_email(datetime.now(SHANGHAI))
                current = outbox.delivery_for_report(job["report_id"])
                assert current["delivery_id"] == delivery["delivery_id"]
                assert current["message_id"] == failed["message_id"]
                assert current["attempt_count"] == 1 and current["recipients"] == delivery["recipients"]
                relay.send_message.assert_called_once()
                message = relay.send_message.call_args.args[0]
                attachment, = message.iter_attachments()
                assert attachment.get_payload(decode=True) == original
                assert outbox.delivery_state(current["delivery_id"]) == "sent"

            if calendar_day:
                day = NOW.date() - timedelta(days=1)
                lines["Cutter01"].report_provider.refresh_summary("workshop:source", {"start": day, "end": day})
                with TestClient(create_app(site.deployment)) as client:
                    client.post("/api/v1/auth/login", json={"username": "planner", "password": PASSWORD}).raise_for_status()
                    response = client.get("/api/v1/workshop/range", params={
                        "device_id": "Cutter01", "start_date": day, "end_date": day, "page_size": 100,
                    })
                    response.raise_for_status()
                    assert_calendar_day_report(response.json()["data"], html)


def assert_calendar_day_report(data: dict, html: Path) -> None:
    """The web report uses local calendar days. Compare an explicit midnight-to-midnight export."""
    report = data["report"]
    rows = data["items"]
    assert report["period_start"] == report["period_end"] == "2024-02-29"
    assert report["item_count"] == data["total"] == len(rows) == 14
    assert report["cut_length_m"] == pytest.approx(sum(row["cut_length"] for row in rows))
    assert report["work_time_seconds"] == sum(row["work_time"] for row in rows)
    trend, = data["trend"]
    assert trend["report_date"] == report["period_start"]
    assert trend["task_count"] == report["item_count"]
    for key in ("cut_length_m", "work_time_seconds"):
        assert trend[key] == report[key]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(html.as_uri())
        period = "2024-02-29 00:00 至 2024-03-01 00:00"
        assert period in page.locator("body").inner_text()
        # The combined report includes other machines. Match the selected device only.
        device = page.locator(".sc-device").filter(has_text="20KW切割机")
        cut = f"{report['cut_length_m']:,.2f} 米"
        tasks = f"{len(rows)} 项"
        hours, remainder = divmod(int(report["work_time_seconds"]), 3600)
        duration = f"{hours:02}:{remainder // 60:02}:{remainder % 60:02}"
        assert device.locator(".sc-production > div:first-child > strong").inner_text() == cut
        assert device.locator(".sc-metrics strong").all_inner_texts()[:2] == [tasks, duration]
        details = page.locator('table[aria-label="20KW切割机任务明细"] tbody tr').evaluate_all(
            """rows => rows.map(row => Array.from(row.cells, cell =>
                cell.querySelector('time')?.dateTime ?? cell.textContent.trim()))"""
        )
        assert len(details) == len(rows)
        buckets = [0] * 12
        for cells, item in zip(details, rows, strict=True):
            assert cells[:4] == [item[key] for key in ("project_code", "ship_no", "segment_name", "program_no")]
            assert cells[7] == f"{item['cut_length']:.2f}"
            assert cells[10] == f"{item['groove_length']:.2f}"
            local = datetime.fromisoformat(item["production_time"]).astimezone(SHANGHAI)
            end = local + timedelta(seconds=item["work_time"])
            assert cells[4:6] == [local.isoformat(), end.isoformat()]
            assert end.date().isoformat() == report["period_start"]
            buckets[end.hour // 2] += 1
        series = page.locator("#comprehensive-trend").evaluate("""el =>
            echarts.getInstanceByDom(el).getOption().series.find(s => s.name === '20KW切割机').data""")
        assert series == buckets
        browser.close()

    with pdfium.PdfDocument(PdfService().render(html)) as pdf:
        text = "".join(page.get_textpage().get_text_bounded() for page in pdf)
        assert period in text
        card = text.split("20KW切割机", 1)[1].split("30KW切割机", 1)[0]
        assert cut in card and tasks in card and duration in card


def test_unexpected_analysis_error_stops_delivery_without_retry(tmp_path: Path):
    with (
        isolated_site(tmp_path, model_port=12345) as site,
        closing(build_runtime(site.deployment, role="worker")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        schedule = night_schedule(site)
        service = runtime.automation_service
        service.run_now(schedule["schedule_id"], NOW)
        assert service.reconcile_runs(NOW) == 1
        job = runtime.metadata.claim_next_job(NOW.isoformat())
        lines = runtime.database_runtime.current_context.lines
        worker = ReportWorker(
            site.settings, runtime.metadata, automation_service=service,
            pipelines={k: line.pipeline for k, line in lines.items() if line.pipeline is not None},
        )
        with patch("httpx.Client.stream", side_effect=KeyError("missing_field")) as model:
            worker._process_report(job, SHANGHAI)
        assert model.called
        saved = runtime.metadata.get_job(job["report_id"])
        assert saved["status"] == "failed"
        assert saved["error_code"] == "REPORT_ANALYSIS_FAILED"
        assert saved["analysis_attempts"] == 0
        assert runtime.automation.deliveries.delivery_for_report(job["report_id"]) is None
