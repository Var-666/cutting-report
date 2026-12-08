from __future__ import annotations
import pytest
from dataclasses import replace
from datetime import datetime
from app.services.retention_service import RetentionService


from tests.retention_fixtures import NOW
from tests.retention_fixtures import OLD
from tests.retention_fixtures import RECENT
from tests.retention_fixtures import _alarm
from tests.retention_fixtures import _repositories
from tests.retention_fixtures import seed_workshop_history
from tests.retention_fixtures import settings


@pytest.mark.parametrize("delivery_status", ["pending", "unknown", "cancelled"])
def test_unified_retention_removes_only_expired_terminal_data(state_database, tmp_path, delivery_status) -> None:
    (
        database,
        workshop,
        metadata,
        automation,
        alarms,
        dispatches,
        downloads,
        retention,
        admin,
    ) = _repositories(state_database, tmp_path)
    cfg = replace(
        settings,
        project_root=tmp_path,
        report_retention_days=365,
        analysis_retention_days=90,
        alarm_retention_days=365,
        dispatch_retention_days=365,
        audit_retention_days=365,
        retention_cleanup_batch_size=100,
    )

    metadata.create_job(
        report_id="old-report",
        report_date="2025-01-01",
        project_code=None,
        ship_no=None,
        request_id="test-old",
        created_at=OLD,
    )
    metadata.update_status(
        "old-report",
        "completed",
        "完成",
        finished_at=OLD,
    )
    metadata.save_report(
        report_id="old-report",
        filename="old.html",
        relative_path="2025/01/old.html",
        file_size=4,
        sha256="old",
        task_count=1,
        generated_at=OLD,
        system_version="test",
    )
    old_html = cfg.reports_dir / "2025" / "01" / "old.html"
    old_pdf = old_html.with_suffix(".pdf")
    old_html.parent.mkdir(parents=True)
    old_html.write_text("old", encoding="utf-8")
    old_pdf.write_bytes(b"pdf")
    metadata.create_job(
        report_id="active-report",
        report_date="2025-01-01",
        project_code=None,
        ship_no=None,
        request_id="test-active",
        created_at=OLD,
    )

    metadata.save_analysis(
        cache_key="old-analysis",
        report_type="equipment",
        report_date="2025-01-01",
        input_hash="old",
        data_version="old",
        status="ok",
        mode="llm",
        model_name="test",
        prompt_version="v1",
        result={"summary": "old"},
        generated_at=OLD,
    )
    metadata.save_analysis(
        cache_key="recent-analysis",
        report_type="equipment",
        report_date="2026-09-20",
        input_hash="new",
        data_version="new",
        status="ok",
        mode="llm",
        model_name="test",
        prompt_version="v1",
        result={"summary": "recent"},
        generated_at=RECENT,
    )

    old_time = datetime.fromisoformat(OLD)
    alarms.ingest([_alarm(1, closed=True)], now=old_time, cursor=1, debounce_minutes=10)
    old_incident = alarms.list_incidents("closed")[0]
    alarm_report_id = alarms.reports.reserve_report(
        proposed_report_id="old-alarm-report",
        emission_key="old-alarm",
        machine_no="20kw切割机",
        incident_ids=[old_incident["incident_id"]],
        now=OLD,
    )
    alarm_html = cfg.reports_dir / "alarms" / "2025" / "01" / "old.html"
    alarm_pdf = alarm_html.with_suffix(".pdf")
    alarm_html.parent.mkdir(parents=True)
    alarm_html.write_text("alarm", encoding="utf-8")
    alarm_pdf.write_bytes(b"alarm-pdf")
    alarms.reports.complete_report(
        alarm_report_id,
        analysis={"summary": "old"},
        html_relative_path="alarms/2025/01/old.html",
        pdf_relative_path="alarms/2025/01/old.pdf",
        pdf_filename="old.pdf",
        file_size=9,
        sha256="alarm",
        model_status="ok",
        completed_at=OLD,
    )
    alarms.ingest(
        [_alarm(2, closed=False)],
        now=datetime.fromisoformat(RECENT),
        cursor=2,
        debounce_minutes=10,
    )
    open_incident = alarms.list_incidents("open")[0]
    active_alarm_report_id = alarms.reports.reserve_report(
        proposed_report_id="active-alarm-report",
        emission_key="active-alarm",
        machine_no="20kw切割机",
        incident_ids=[open_incident["incident_id"]],
        now=OLD,
    )
    active_alarm_html = cfg.reports_dir / "alarms" / "active.html"
    active_alarm_pdf = active_alarm_html.with_suffix(".pdf")
    active_alarm_html.parent.mkdir(parents=True, exist_ok=True)
    active_alarm_html.write_text("active", encoding="utf-8")
    active_alarm_pdf.write_bytes(b"active-pdf")
    alarms.reports.complete_report(
        active_alarm_report_id,
        analysis={"summary": "active"},
        html_relative_path="alarms/active.html",
        pdf_relative_path="alarms/active.pdf",
        pdf_filename="active.pdf",
        file_size=10,
        sha256="active",
        model_status="ok",
        completed_at=OLD,
    )

    dispatch_data = {
        "document_id": "doc-old",
        "project_id": "project",
        "project_name": "项目",
        "catalog_id": None,
        "catalog_title": None,
        "version_id": "version",
        "version": "1",
        "document_no": "old.GEN",
        "relative_path": "old.GEN",
        "machine_ip": "10.1.1.1",
        "material": "AH36",
        "thickness": 10,
        "quantity": 1,
        "status": "sent",
        "source_mode": "http",
    }
    old_dispatch = dispatches.create(dispatch_data, user=admin, now=OLD)
    active_dispatch = dispatches.create(
        {**dispatch_data, "document_id": "doc-active", "status": "ready"},
        user=admin,
        now=OLD,
    )
    downloads.save(
        {
            "download_id": f"dl_{'a' * 32}",
            "document_id": "doc-old",
            "status": "downloaded",
            "created_at": OLD,
            "updated_at": OLD,
            "file_deleted_at": OLD,
        }
    )

    seed_workshop_history(database, admin)

    schedule = automation.create_schedule(
        {
            "device_id": "Cutter01",
            "name": "旧任务",
            "report_type": "equipment",
            "frequency": "daily",
            "run_time": "08:00",
            "weekday": None,
            "month_day": None,
            "report_period": "current_day",
            "recipients": ["test@example.com"],
            "subject_template": "测试",
            "chart_type": "bar_line",
            "attach_report": True,
            "max_attempts": 1,
            "enabled": False,
            "next_run_at": RECENT,
        },
        user=admin,
        now=OLD,
    )
    old_run = automation.reserve_run(
        schedule,
        scheduled_for=OLD,
        report_date="2025-01-01",
        trigger_type="manual",
        now=OLD,
    )
    assert old_run is not None
    cancelled = delivery_status == "cancelled"
    if cancelled:
        assert automation.cancel_manual_run(old_run["run_id"], now=OLD)["status"] == "cancelled"
    else:
        automation.mark_run(old_run["run_id"], "failed", now=OLD, error="old")

    metadata.create_job(
        report_id="pending-delivery-report",
        report_date="2025-01-02",
        project_code=None,
        ship_no=None,
        request_id="test-pending-delivery",
        created_at=OLD,
    )
    metadata.update_status(
        "pending-delivery-report",
        "completed",
        "完成",
        finished_at=OLD,
    )
    metadata.save_report(
        report_id="pending-delivery-report",
        filename="pending.html",
        relative_path="2025/01/pending.html",
        file_size=7,
        sha256="pending",
        task_count=1,
        generated_at=OLD,
        system_version="test",
    )
    pending_file = cfg.reports_dir / "2025" / "01" / "pending.html"
    pending_file.write_text("pending", encoding="utf-8")
    pending_pdf = pending_file.with_suffix(".pdf")
    pending_pdf.write_bytes(b"pdf")
    pending_run = automation.reserve_run(
        schedule,
        scheduled_for="2025-01-02T08:00:00+08:00",
        report_date="2025-01-02",
        trigger_type="manual",
        now=OLD,
    )
    assert pending_run is not None
    automation.attach_report(
        pending_run["run_id"],
        "pending-delivery-report",
        now=OLD,
    )
    assert automation.deliveries.enqueue_delivery(
        "pending-delivery-report",
        subject="待发送",
        now=OLD,
    ) is not None
    if delivery_status == "unknown":
        delivery = automation.deliveries.claim_delivery(OLD)
        automation.deliveries.mark_delivery_unknown(delivery, now=OLD)
    elif cancelled:
        assert automation.cancel_manual_run(pending_run["run_id"], now=OLD)["status"] == "cancelled"

    with database.connect() as connection:
        connection.execute(
            "\n            INSERT INTO workshop_confirmation_audits (\n                audit_id, task_id, action, reason, operated_by_id,\n                operated_by_name, operated_by_role, operated_at, scope_machine_no\n            ) VALUES ('audit-old', 'task-old', 'admin_revoke', 'old', %s, %s, 'admin', %s, 'Cutter01')\n            ",
            (admin["user_id"], admin["display_name"], OLD),
        )
        connection.execute(
            "\n            INSERT INTO workshop_confirmation_audits (\n                audit_id, task_id, action, reason, operated_by_id,\n                operated_by_name, operated_by_role, operated_at, scope_machine_no\n            ) VALUES ('audit-recent', 'task-recent', 'admin_revoke', 'recent', %s, %s, 'admin', %s, 'Cutter01')\n            ",
            (admin["user_id"], admin["display_name"], RECENT),
        )
        connection.execute(
            "\n            INSERT INTO admin_role_audits (\n                audit_id, subject_user_id, subject_external_id, action,\n                operated_by_id, operated_by_name, operated_at\n            ) VALUES ('admin-audit-old', %s, 'external-old', 'grant', %s, %s, %s)\n            ",
            (admin["user_id"], admin["user_id"], admin["display_name"], OLD),
        )

    result = RetentionService(cfg, retention).cleanup_expired(now=NOW)
    assert result["records"] == {
        "reports": 2 if cancelled else 1,
        "automation_runs": 1,
        "workshop_reports": 1,
        "workshop_items": 2,
        "workshop_confirmations": 1,
        "analyses": 1,
        "alarm_reports": 1,
        "alarm_incidents": 1,
        "alarm_events": 1,
        "dispatches": 1,
        "download_records": 1,
        "confirmation_audits": 1,
        "admin_audits": 1,
    }
    assert result["files"] == {"deleted": 6 if cancelled else 4, "missing": 0, "failed": 0}
    assert metadata.get_job("old-report") is None
    assert metadata.get_job("active-report") is not None
    assert (metadata.get_job("pending-delivery-report") is None) == cancelled
    assert pending_file.is_file() != cancelled
    assert pending_pdf.is_file() != cancelled
    assert not old_html.exists() and not old_pdf.exists()
    assert not alarm_html.exists() and not alarm_pdf.exists()
    assert active_alarm_html.is_file() and active_alarm_pdf.is_file()
    assert alarms.reports.get_report("active-alarm-report") is not None
    assert metadata.get_analysis(
        "recent-analysis",
        report_type="equipment",
        report_date="2026-09-20",
        data_version="new",
    ) is not None
    assert alarms.list_incidents("open")[0]["latest_alarm_id"] == 2
    assert dispatches.get(old_dispatch["dispatch_id"]) is None
    assert dispatches.get(active_dispatch["dispatch_id"]) is not None
    with database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_confirmation_audits WHERE audit_id='audit-recent'"
        ).fetchone()['count'] == 1
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_reports WHERE report_id='workshop-old'"
        ).fetchone()['count'] == 0
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_confirmations WHERE task_id='task-old'"
        ).fetchone()['count'] == 0
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_reports WHERE report_id='workshop-recent'"
        ).fetchone()['count'] == 1
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_confirmations WHERE task_id='task-recent'"
        ).fetchone()['count'] == 1
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM workshop_confirmations WHERE task_id='task-shared'"
        ).fetchone()['count'] == 1
        assert connection.execute(
            'SELECT COUNT(*) AS count FROM retention_file_deletions'
        ).fetchone()['count'] == 0

    repeated = RetentionService(cfg, retention).cleanup_expired(now=NOW)
    assert not any(repeated["records"].values())
    assert repeated["files"] == {"deleted": 0, "missing": 0, "failed": 0}
