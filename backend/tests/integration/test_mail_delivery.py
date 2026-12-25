import pytest

from app.database.retention import RetentionRepository
from app.modules.automation.delivery_repository import DeliveryRepository
from app.modules.automation.repository import AutomationRepository
from app.modules.reports.repository import MetadataRepository
from tests.site import PASSWORD, Site

NOW = "2026-10-09T08:00:00+08:00"
LATER = "2026-10-09T08:10:00+08:00"
DAY = "2026-10-08"
RECIPIENTS = ["accepted@example.org", "busy@example.org", "invalid@example.org"]


def test_only_temporary_refusals_retry_with_original_message_id(outbox: DeliveryRepository) -> None:
    first = outbox.claim_delivery(NOW)
    refused = {"busy@example.org": (450, b"busy"), "invalid@example.org": (550, b"no mailbox")}
    outbox.mark_delivery_refused(
        first, refused, message_id=first["message_id"], next_attempt_at=LATER, now=NOW
    )
    assert outbox.claim_delivery(NOW) is None
    retry = outbox.claim_delivery(LATER)
    assert retry["recipients"] == ["busy@example.org"]
    assert retry["message_id"] == first["message_id"]
    outbox.mark_delivery_sent(retry, message_id=retry["message_id"], now=LATER)
    saved = outbox.delivery_for_report("daily")
    assert saved["recipient_results"] == {
        "accepted@example.org": {"status": "accepted"},
        "busy@example.org": {"status": "accepted"},
        "invalid@example.org": {"status": "refused", "code": 550},
    }
    assert outbox.claim_delivery(LATER) is None


def test_unknown_acceptance_requires_per_recipient_evidence_before_manual_retry(
    site: Site,
    outbox: DeliveryRepository,
) -> None:
    attempt = outbox.claim_delivery(NOW)
    outbox.mark_delivery_unknown(attempt, now=NOW)
    key = attempt["delivery_id"]
    assert outbox.claim_delivery(LATER) is None
    assert not outbox.retry_delivery(key, now=LATER)
    assert outbox.dismiss_delivery(key, now=LATER) is False
    reviewer = site.account("reviewer", "admin")
    decisions = [
        dict(recipient=address, outcome="accepted" if index < 2 else "not_accepted")
        for index, address in enumerate(RECIPIENTS)
    ]

    def resolve(outcomes: list[dict]) -> bool:
        return outbox.resolve_unknown_delivery(
            key,
            message_id=attempt["message_id"],
            outcomes=outcomes,
            evidence_note="核对服务器日志 108",
            user=reviewer,
            now=LATER,
        )

    with pytest.raises(ValueError):
        resolve(decisions[:-1])
    assert outbox.delivery_state(key) == "unknown"
    assert resolve(decisions)
    assert len(outbox.delivery_resolutions(key)) == 1
    assert outbox.claim_delivery(LATER) is None
    assert outbox.retry_delivery(key, now=LATER)
    assert outbox.claim_delivery(LATER)["recipients"] == ["invalid@example.org"]


def test_dismiss_failed_delivery_keeps_history_and_stops_retry(site: Site, outbox: DeliveryRepository) -> None:
    from fastapi.testclient import TestClient
    from app.main import create_app

    key = outbox.delivery_for_report("daily")["delivery_id"]
    path = f"/api/v1/automation/deliveries/{key}"
    with TestClient(create_app(site.deployment)) as client:
        client.post("/api/v1/auth/login", json={"username": "scheduler", "password": PASSWORD}).raise_for_status()
        assert client.delete(path + "-missing").status_code == 404
        assert client.delete(path).status_code == 409
        attempt = outbox.claim_delivery(NOW)
        assert client.delete(path).status_code == 409
        outbox.mark_delivery_failed(attempt, error="认证失败", next_attempt_at=LATER, now=NOW, retryable=False)
        with outbox.connect() as writer:
            writer.execute("SELECT 1 FROM email_deliveries WHERE delivery_id=%s FOR UPDATE", (key,))
            assert client.delete(path).status_code == 409
        result = client.delete(path)
        assert result.status_code == 200 and result.json()["data"] == {"deleted": True}
        assert client.delete(path).status_code == 409
        assert client.post(path + "/retry").status_code == 409
        history = client.get("/api/v1/automation/deliveries").json()["data"]
        assert history["total"] == 1
        saved = history["items"][0]
        assert saved["status"] == "cancelled" and saved["last_error"] == "认证失败"
        assert client.get("/api/v1/automation/status").json()["data"]["summary"]["delivery_failed"] == 0
    schedules = AutomationRepository(site.db)
    assert schedules.get_run(attempt["run_id"])["status"] == "cancelled"
    assert schedules.list_schedules()[0]["last_status"] == "cancelled"
    assert outbox.claim_delivery(LATER) is None


@pytest.mark.parametrize("implicit", [True, False], ids=["ssl", "starttls"])
def test_smtp_rejects_untrusted_peers_before_authentication(site: Site, monkeypatch, implicit: bool) -> None:
    from dataclasses import replace
    import smtplib
    import ssl

    from app.modules.automation.email import EmailDeliveryFailure, EmailService

    class Relay:
        def __init__(self, host, port, *, timeout, context=None):
            if implicit:
                self.starttls(context=context)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def starttls(self, *, context=None):
            assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
            raise ssl.SSLCertVerificationError("untrusted test peer")

        def login(self, *_):
            pytest.fail("authentication attempted after TLS rejection")

    monkeypatch.setattr(smtplib, "SMTP_SSL" if implicit else "SMTP", Relay)
    settings = replace(site.settings, smtp_enabled=True, smtp_host="relay.invalid", smtp_username="sender",
                       smtp_from_email="sender@example.org", smtp_use_ssl=implicit, smtp_use_tls=not implicit)
    with pytest.raises(EmailDeliveryFailure) as failure:
        EmailService(settings).send(dict(recipients=RECIPIENTS, subject="日报", schedule_name="日报",
                                         report_date=DAY), None)
    assert isinstance(failure.value.__cause__, ssl.SSLCertVerificationError)


def test_cleanup_skips_uncommitted_retry_and_only_queues_completed_delivery(site: Site, outbox: DeliveryRepository):
    MetadataRepository(site.db, device_id="Cutter01").update_status("daily", "completed", "done", finished_at=NOW)
    for _ in range(3):
        item = outbox.claim_delivery(NOW)
        outbox.mark_delivery_failed(item, error="offline", now=NOW, next_attempt_at=NOW)

    def cleanup():
        with site.db.connect() as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            return RetentionRepository(site.db, connection=conn).cleanup_expired_records(
                report_cutoff=LATER, alarm_cutoff=None, analysis_cutoff=None, dispatch_cutoff=None,
                audit_cutoff=None, queued_at=LATER, batch_size=10,
            )["reports"]

    retention = RetentionRepository(site.db)
    with site.db.connect() as writer:
        assert DeliveryRepository(site.db, connection=writer).retry_delivery(item["delivery_id"], now=LATER)
        assert cleanup() == 0
    assert not retention.has_pending_file_deletions()
    delivery = outbox.claim_delivery(LATER)
    assert delivery["delivery_id"] == item["delivery_id"]
    assert outbox.mark_delivery_sent(delivery, message_id=delivery["message_id"], now=LATER)
    assert cleanup() == 1
    assert [row["relative_path"] for row in retention.list_file_deletions(10)] == ["daily.pdf"]


@pytest.mark.parametrize("reserved_at", [NOW, LATER])
def test_historical_delivery_does_not_overwrite_new_run(site: Site, outbox: DeliveryRepository, reserved_at):
    schedules = AutomationRepository(site.db)
    attempt = outbox.claim_delivery(NOW)
    old = schedules.get_run(attempt["run_id"])
    schedule = schedules.get_schedule(old["schedule_id"])
    new = schedules.reserve_run(schedule, trigger_type="manual", scheduled_for=LATER, report_date=DAY, now=reserved_at)
    schedules.mark_run(new["run_id"], "sent", now=LATER)
    outbox.mark_delivery_unknown(attempt, now=LATER)
    assert schedules.get_run(old["run_id"])["status"] == "unknown"
    assert schedules.get_schedule(old["schedule_id"])["last_status"] == "sent"


def test_unmatched_refusal_blocks_all_retries(outbox: DeliveryRepository):
    attempt = outbox.claim_delivery(NOW)
    outbox.mark_delivery_refused(attempt, {RECIPIENTS[1]: (450, b"busy"), "other@example.org": (550, b"bad")},
                                 message_id=attempt["message_id"], next_attempt_at=LATER, now=NOW)
    saved = outbox.delivery_for_report("daily")
    assert saved["status"] == "unknown"
    assert saved["recipient_results"] == {key: {"status": "unknown"} for key in RECIPIENTS}
    assert outbox.claim_delivery(LATER) is None


def test_legacy_recipient_matches_smtp_envelope_and_only_busy_address_retries(site: Site, outbox, monkeypatch):
    from dataclasses import replace
    import smtplib

    from app.modules.automation.email import EmailRecipientsRefused, EmailService
    from app.modules.automation.routes import SchedulePayload

    addresses = ["<Busy@example.org>", "车间 <accepted@example.org>", *RECIPIENTS]
    payload = dict(name="日报", device_id="Cutter01", report_type="workshop")
    assert SchedulePayload(**payload, recipients=addresses).recipients == [RECIPIENTS[i] for i in (1, 0, 2)]
    assert SchedulePayload(**payload, recipients=["a@example.org (other)"]).recipients == ["a@example.org"]
    for bad in ("a@b@c", "a@example.org\r\nBcc: other@example.org", "a@example.org,other@example.org"):
        with pytest.raises(ValueError):
            SchedulePayload(**payload, recipients=[bad])

    class Relay(smtplib.SMTP):
        def __init__(self, *args, **kwargs):
            super().__init__()

        def __exit__(self, *args):
            pass

        def ehlo_or_helo_if_needed(self):
            pass

        def sendmail(self, sender, targets, *args, **kwargs):
            assert targets == [RECIPIENTS[i] for i in (1, 0, 2)]
            return {targets[0]: (450, b"busy"), targets[2]: (550, b"bad")}

    monkeypatch.setattr(smtplib, "SMTP", Relay)
    settings = replace(site.settings, smtp_enabled=True, smtp_host="relay.invalid", smtp_username="",
                       smtp_from_email="sender@example.org", smtp_use_ssl=False, smtp_use_tls=False)
    delivery = outbox.claim_delivery(NOW)
    delivery["recipients"] = addresses
    with pytest.raises(EmailRecipientsRefused) as error:
        EmailService(settings).send(delivery, None)
    outbox.mark_delivery_refused(delivery, error.value.recipients, message_id=error.value.message_id,
                                 next_attempt_at=LATER, now=NOW)
    retry = outbox.claim_delivery(LATER)
    assert retry["recipient_results"][RECIPIENTS[1]] == {"status": "refused", "code": 450}
    assert retry["recipient_results"][RECIPIENTS[0]] == {"status": "accepted"}
    assert retry["recipient_results"][RECIPIENTS[2]] == {"status": "refused", "code": 550}
    assert retry["recipients"] == [RECIPIENTS[1]]
    assert retry["message_id"] == delivery["message_id"]


@pytest.mark.parametrize("newer", [False, True])
def test_retry_only_updates_own_schedule_status(site: Site, outbox: DeliveryRepository, newer: bool):
    schedules = AutomationRepository(site.db)
    run = schedules.get_run_for_report("daily")
    schedule_id = run["schedule_id"]
    assert schedules.get_schedule(schedule_id)["last_status"] == "email_pending"
    attempt = outbox.claim_delivery(NOW)
    outbox.mark_delivery_failed(attempt, error="rejected", now=NOW, next_attempt_at=LATER, retryable=False)
    assert schedules.get_schedule(schedule_id)["last_status"] == "failed"
    if newer:
        new = schedules.reserve_run(schedules.get_schedule(schedule_id), trigger_type="manual",
                                    scheduled_for=LATER, report_date=DAY, now=NOW)
        schedules.mark_run(new["run_id"], "sent", now=LATER)
    assert outbox.retry_delivery(attempt["delivery_id"], now=LATER)
    assert outbox.delivery_for_report("daily")["status"] == "pending"
    assert schedules.get_run(run["run_id"])["status"] == "email_pending"
    assert schedules.get_schedule(schedule_id)["last_status"] == ("sent" if newer else "email_pending")


@pytest.mark.parametrize("code", [452, 552])
def test_smtp_data_rejection_retries_until_accepted(site: Site, outbox, code: int):
    import smtplib
    from dataclasses import replace
    from datetime import datetime, timedelta
    from hashlib import sha256
    from unittest.mock import patch

    from app.modules.automation.delivery import DeliveryService
    from app.modules.automation.email import EmailService
    from app.modules.automation.runtime import StaticAutomationSettings

    settings = replace(site.settings, smtp_enabled=True, smtp_from_email="bot@example.org", smtp_host="relay.invalid",
                       smtp_username="", smtp_use_ssl=False, smtp_use_tls=False)
    path = settings.reports_dir / "daily.html"
    html = b'<!doctype html><title>report</title><main class="industrial-document">sample<footer>end</footer></main>'
    path.write_bytes(html)
    with outbox.connect() as connection:
        connection.execute("UPDATE report_jobs SET ai_status='success' WHERE report_id='daily'")
        connection.execute("""UPDATE reports SET relative_path='daily.html', filename='daily.html',
            file_size=%s, sha256=%s WHERE report_id='daily'""", (len(html), sha256(html).hexdigest()))
    with patch("smtplib.SMTP") as smtp:
        relay = smtp.return_value.__enter__.return_value
        relay.send_message.side_effect = [smtplib.SMTPDataError(code, b"size exceeded"), {}]
        service = DeliveryService(settings, outbox, EmailService(settings), StaticAutomationSettings(settings))
        now = datetime.fromisoformat(NOW)
        assert service.process_next_email(now)
        delivery = outbox.delivery_for_report("daily")
        assert delivery["status"] == "retry_wait"
        assert str(code) in delivery["last_error"]
        assert service.process_next_email(now + timedelta(hours=2))
        assert relay.send_message.call_count == 2
        assert outbox.delivery_for_report("daily")["status"] == "sent"


@pytest.mark.parametrize("state", ["missing", "changed", "accepted", "no_metadata"])
def test_archive_damage_retries_same_delivery_without_regenerating(site: Site, outbox, state):
    from datetime import datetime
    from hashlib import sha256
    from unittest.mock import patch

    from app.modules.automation.delivery import DeliveryService
    from app.modules.automation.email import EmailService
    from app.modules.automation.runtime import StaticAutomationSettings

    original = outbox.delivery_for_report("daily")
    jobs = MetadataRepository(site.db)
    if state == "changed":
        (site.settings.reports_dir / "daily.html").write_bytes(b"wrong")
    with outbox.connect() as connection:
        connection.execute("UPDATE report_jobs SET status='completed', ai_status='success' WHERE report_id='daily'")
        connection.execute("""UPDATE reports SET relative_path='daily.html', filename='daily.html',
            file_size=5, sha256=%s WHERE report_id='daily'""", (sha256(b"right").hexdigest(),))
        if state == "no_metadata":
            connection.execute("DELETE FROM reports WHERE report_id='daily'")
    when = NOW
    if state == "accepted":
        first = outbox.claim_delivery(NOW)
        outbox.mark_delivery_refused(first, {"busy@example.org": (450, b"busy")},
                                     message_id=first["message_id"], next_attempt_at=LATER, now=NOW)
        when = LATER
    with patch("smtplib.SMTP") as smtp:
        worker = DeliveryService(site.settings, outbox, EmailService(site.settings), StaticAutomationSettings(site.settings))
        assert worker.process_next_email(datetime.fromisoformat(when))
        smtp.assert_not_called()
    saved = outbox.delivery_for_report("daily")
    run = AutomationRepository(site.db).get_run(original["run_id"])
    assert saved["status"] == run["status"] == "retry_wait"
    assert run["report_id"] == "daily" and saved["delivery_id"] == original["delivery_id"]
    assert jobs.claim_next_job(LATER) is None
    assert saved["attempt_count"] == (2 if state == "accepted" else 1)
    if state == "accepted":
        assert saved["recipient_results"]["accepted@example.org"]["status"] == "accepted"
        assert saved["recipients"] == ["busy@example.org"]
    if state == "no_metadata":
        from app.modules.automation.contracts import EmailDelivery

        schedules = AutomationRepository(site.db)
        for _ in range(2):
            due = datetime.fromisoformat(saved["next_attempt_at"])
            assert worker.process_next_email(due)
            saved = outbox.delivery_for_report("daily")
        assert saved["attempt_count"] == saved["max_attempts"] == 3
        rows, total = outbox.list_deliveries(page=1, page_size=10, search="日报")
        assert total == schedules.summary()["delivery_failed"] == 1
        visible = EmailDelivery.model_validate(rows[0])
        assert visible.status == "failed" and visible.delivery_id == saved["delivery_id"]
        assert visible.filename is visible.relative_path is visible.generated_at is None
        assert "archive_rebuild_count" not in rows[0]


@pytest.mark.parametrize("partial", [False, True])
def test_only_unanalyzed_reports_without_accepted_recipients_are_rebuilt(site: Site, outbox, partial):
    from datetime import datetime
    from app.modules.automation.delivery import DeliveryService
    from app.modules.automation.email import EmailService
    from app.modules.automation.runtime import StaticAutomationSettings

    worker = DeliveryService(site.settings, outbox, EmailService(site.settings), StaticAutomationSettings(site.settings))
    with outbox.connect() as connection:
        connection.execute("UPDATE report_jobs SET status='completed', ai_status='waiting' WHERE report_id='daily'")
    original = outbox.delivery_for_report("daily")
    if partial:
        first = outbox.claim_delivery(NOW)
        outbox.mark_delivery_refused(first, {"busy@example.org": (450, b"busy")},
                                     message_id=first["message_id"], next_attempt_at=LATER, now=NOW)
    assert worker.process_next_email(datetime.fromisoformat(LATER))
    saved = outbox.delivery_for_report("daily")
    run = AutomationRepository(site.db).get_run(original["run_id"])
    jobs = MetadataRepository(site.db)
    if partial:
        assert saved["status"] == "failed" and run["report_id"] == "daily"
        assert saved["recipient_results"]["accepted@example.org"]["status"] == "accepted"
        assert jobs.claim_next_job(LATER) is None
    else:
        assert saved["status"] == "analysis_wait" and saved["attempt_count"] == 0
        assert run["report_id"] != "daily" and run["status"] == "generating"
        old, new = jobs.get_job("daily"), jobs.get_job(run["report_id"])
        for key in ("device_id", "report_date", "parameters_json", "period_start", "period_end"):
            assert old[key] == new[key]
        assert new["created_at"] == LATER and new["status"] == "pending"
    assert outbox.claim_delivery(LATER) is None


@pytest.mark.parametrize("newer", [True, False])
def test_recovery_marks_only_current_schedule_unknown(site: Site, outbox, newer):
    from app.database.coordination import CoordinationRepository
    from app.database.postgres import execution_scope

    schedules = AutomationRepository(site.db)
    attempt = outbox.claim_delivery(NOW)
    run = schedules.get_run(attempt["run_id"])
    if newer:
        schedule = schedules.get_schedule(run["schedule_id"])
        latest = schedules.reserve_run(schedule, trigger_type="manual", scheduled_for=LATER, report_date=DAY, now=LATER)
        schedules.mark_run(latest["run_id"], "sent", now=LATER)
    owner = CoordinationRepository(site.db).acquire("automation", ttl=60)
    assert owner
    with execution_scope(site.db, "automation", owner):
        outbox.recover_interrupted_deliveries()
    assert schedules.list_schedules()[0]["last_status"] == ("sent" if newer else "unknown")
    assert schedules.get_run(run["run_id"])["status"] == "unknown"
    assert outbox.delivery_for_report("daily")["recipient_results"] == {a: {"status": "unknown"} for a in RECIPIENTS}
    assert outbox.claim_delivery(LATER) is None
