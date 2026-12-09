from __future__ import annotations
from dataclasses import replace
from datetime import timedelta
from app.services.retention_service import RetentionService


from tests.retention_fixtures import NOW
from tests.retention_fixtures import OLD
from tests.retention_fixtures import RECENT
from tests.retention_fixtures import _alarm
from tests.retention_fixtures import _repositories
from tests.retention_fixtures import settings


def test_dispatch_summary_survives_history_retention_and_still_appears_in_file_list(state_database, tmp_path):
    from app.modules.pdm.repository import MockPdmRepository
    from app.modules.dispatch.service import CuttingDispatchService
    from app.services.file_source import DisabledFileSource

    *_, dispatches, _downloads, retention, admin = _repositories(state_database, tmp_path)
    pdm = MockPdmRepository()
    source = pdm.files[0]
    task = dispatches.create(dict(
        document_id=source["document_id"], version_id=source["version_id"],
        project_id=source["project_id"], document_no=source["document_no"],
        relative_path="cut.GEN", machine_ip="10.1.1.1", quantity=1,
        status="sent", stage="complete", source_mode="http",
    ), user=admin, now=OLD)
    result = retention.cleanup_expired_records(
        report_cutoff=None, analysis_cutoff=None, alarm_cutoff=None,
        dispatch_cutoff=RECENT, audit_cutoff=None, queued_at=NOW.isoformat(), batch_size=100,
    )
    assert result["dispatches"] == 1
    assert dispatches.get(task["dispatch_id"]) is None
    service = CuttingDispatchService(settings, pdm, dispatches, DisabledFileSource())
    rows = service.list_files(source["project_id"], catalog_id=None, status="all",
                              keyword="", page=1, page_size=20)["items"]
    item = next(item for item in rows if item["document_id"] == source["document_id"])
    assert item["dispatch_status"] == {"status": "sent", "status_label": "已派发", "stage_label": "推送完成"}
    dispatches.initialize()
    assert dispatches.latest_for_files([(source["document_id"], source["version_id"])])


def test_retention_keeps_unresolved_remote_dispatches(state_database, tmp_path):
    *_, dispatches, downloads, retention, admin = _repositories(state_database, tmp_path)
    protected = []
    deletable = []
    for stage, remote_id in [("upload_unknown", None), ("assign_failed", "remote"),
        ("assign_unknown", "remote"), ("cancel_unknown", "remote"), ("created", None),
        ("upload_failed", None)]:
        item = dispatches.create(dict(document_id=f"document-{stage}", project_id="p",
            version_id="v", document_no="cut", relative_path="cut.GEN",
            machine_ip="10.1.1.1", quantity=1, status="push_failed", stage=stage,
            source_mode="http"), user=admin, now=OLD)
        if remote_id:
            dispatches.transition(item["dispatch_id"], expected={"push_failed"},
                status="push_failed", remote_task_id=remote_id, now=OLD)
        (deletable if stage == "upload_failed" else protected).append(item["dispatch_id"])
    for _ in range(2):
        retention.cleanup_expired_records(report_cutoff=None, analysis_cutoff=None,
            alarm_cutoff=None, dispatch_cutoff=RECENT, audit_cutoff=None,
            queued_at=NOW.isoformat(), batch_size=100)
    assert all(dispatches.get(identifier) for identifier in protected)
    assert all(dispatches.get(identifier) is None for identifier in deletable)


def test_alarm_retention_uses_occurrence_and_preserves_reports_with_unresolved_members(state_database, tmp_path):
    database, _workshop, _metadata, _automation, alarms, *_rest, retention, _admin = _repositories(state_database, tmp_path)
    cutoff = NOW - timedelta(days=30)
    # Old alarms may only have been discovered or resolved today. Neither date
    # should extend the requested retention period measured from occurrence.
    rows = [
        {**_alarm(1, closed=True), "remove_time": NOW.isoformat()},
        _alarm(2, closed=False),
        {**_alarm(3, closed=True), "start_time": RECENT},
        {**_alarm(4, closed=True), "start_time": cutoff.strftime("%Y-%m-%d %H:%M:%S")},
        {**_alarm(5, closed=True), "start_time": (cutoff - timedelta(seconds=1)).isoformat()},
    ]
    alarms.ingest(rows, now=NOW, cursor=5, debounce_minutes=10)
    ids = {item["first_alarm_id"]: item["incident_id"] for item in alarms.list_incidents(None)}
    cfg = replace(settings, project_root=tmp_path, alarm_retention_days=30,
                  report_retention_days=0, analysis_retention_days=0,
                  dispatch_retention_days=0, audit_retention_days=0)

    def report(identifier, members, *, failed=False):
        alarms.reports.reserve_report(proposed_report_id=identifier, emission_key=identifier,
            machine_no="Cutter01", incident_ids=[ids[i] for i in members], now=OLD)
        if failed:
            alarms.reports.fail_report(identifier, "生成失败后关联被解除")
            return
        html = cfg.reports_dir / "alarms" / f"{identifier}.html"
        html.parent.mkdir(parents=True, exist_ok=True)
        html.write_text("report", encoding="utf-8")
        html.with_suffix(".pdf").write_bytes(b"pdf")
        html.with_suffix(".pdf.source").write_text("cache signature")
        alarms.reports.complete_report(identifier, analysis={}, model_status="model",
            completed_at=NOW.isoformat(), html_relative_path=f"alarms/{identifier}.html",
            pdf_relative_path=f"alarms/{identifier}.pdf", pdf_filename=f"{identifier}.pdf",
            file_size=3, sha256="test")

    report("expired", [1, 5])
    report("failed-open", [2], failed=True)
    report("shared", [1, 2, 3])
    report("boundary", [4])
    result = RetentionService(cfg, retention).cleanup_expired(now=NOW)

    assert result["records"]["alarm_incidents"] == 2
    assert result["records"]["alarm_events"] == 2
    assert result["records"]["alarm_reports"] == 1
    assert result["files"] == {"deleted": 2, "missing": 0, "failed": 0}
    assert alarms.reports.get_report("expired") is None
    assert {item["first_alarm_id"] for item in alarms.list_incidents(None)} == {2, 3, 4}
    for identifier in ("failed-open", "shared", "boundary"):
        assert alarms.reports.get_report(identifier) is not None
    assert (cfg.reports_dir / "alarms/shared.pdf").is_file()
    assert not (cfg.reports_dir / "alarms/expired.pdf").exists()
    assert (cfg.reports_dir / "alarms/shared.pdf.source").is_file()
    assert not (cfg.reports_dir / "alarms/expired.pdf.source").exists()

    # A shared report is retained until every member is resolved and expired.
    with database.connect() as connection:
        connection.execute("UPDATE alarm_incidents SET status = 'closed'")
    later = RetentionService(cfg, retention).cleanup_expired(now=NOW + timedelta(days=31))
    assert later["records"]["alarm_reports"] == 3
    assert alarms.list_incidents(None) == []
    assert alarms.reports.list_reports() == []
