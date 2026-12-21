import pytest

from app.database.retention import RetentionRepository
from app.modules.automation.delivery_repository import DeliveryRepository
from app.modules.automation.repository import AutomationRepository
from app.modules.reports.repository import MetadataRepository, ReportJobSpec
from tests.site import Site

NOW = "2026-10-09T08:00:00+08:00"
LATER = "2026-10-09T08:10:00+08:00"
DAY = "2026-10-08"
RECIPIENTS = ["accepted@example.org", "busy@example.org", "invalid@example.org"]


@pytest.fixture
def outbox(site: Site) -> DeliveryRepository:
    schedules = AutomationRepository(site.db)
    schedule = schedules.create_schedule(
        dict(
            name="早班日报",
            report_type="workshop",
            frequency="daily",
            run_time="08:00",
            report_period="yesterday",
            recipients=RECIPIENTS,
            subject_template="日报",
            chart_type="bar",
            attach_report=True,
            max_attempts=3,
            enabled=True,
            next_run_at=NOW,
            device_id="Cutter01",
        ),
        user=site.account("scheduler", "admin"),
        now=NOW,
    )
    run = schedules.reserve_run(
        schedule,
        scheduled_for=NOW,
        report_date=DAY,
        trigger_type="scheduled",
        now=NOW,
        next_run_at="2026-10-10T08:00:00+08:00",
    )
    reports = MetadataRepository(site.db, device_id="Cutter01")
    reports.create_job(
        ReportJobSpec(
            report_date=DAY,
            project_code=None,
            ship_no=None,
        ),
        report_id="daily",
        request_id="request",
        created_at=NOW,
    )
    schedules.attach_report(run["run_id"], "daily", now=NOW)
    reports.save_report(
        report_id="daily",
        filename="daily.pdf",
        relative_path="daily.pdf",
        file_size=128,
        sha256="a" * 64,
        task_count=3,
        generated_at=NOW,
        system_version="1",
    )
    schedules.deliveries.enqueue_delivery("daily", subject="日报", now=NOW)
    return schedules.deliveries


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
