"""Exercise smtplib's envelope, DATA and QUIT handling without a network connection."""
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import smtplib

import pytest

from app.modules.automation.delivery import DeliveryService
from app.modules.automation.email import EmailService
from app.modules.automation.runtime import StaticAutomationSettings

NOW = datetime.fromisoformat("2026-10-09T08:00:00+08:00")


@pytest.fixture
def relay(site, outbox, monkeypatch):
    class Relay(smtplib.SMTP):
        data_code = 250
        quit_code = 221
        rcpt_codes = {}
        submissions = []

        def __init__(self, *args, **kwargs):
            super().__init__()
            self.envelope = []

        def ehlo_or_helo_if_needed(self):
            pass

        def mail(self, *args):
            return 250, b"ok"

        def rcpt(self, address, *args):
            code = self.rcpt_codes.get(address, 250)
            if code == 250:
                self.envelope.append(address)
            return code, b"recipient"

        def data(self, content):
            self.submissions.append(self.envelope)
            if self.data_code is None:
                raise smtplib.SMTPServerDisconnected()
            return self.data_code, b"data"

        def docmd(self, cmd, *args):
            return (self.quit_code, b"quit") if cmd == "QUIT" else (250, b"ok")

    settings = replace(site.settings, smtp_enabled=True, smtp_from_email="bot@example.org",
                       smtp_host="relay.invalid", smtp_username="", smtp_use_ssl=False, smtp_use_tls=False)
    html = b'<!doctype html><title>report</title><main class="industrial-document">sample<footer>end</footer></main>'
    (settings.reports_dir / "daily.html").write_bytes(html)
    with outbox.connect() as connection:
        connection.execute("UPDATE report_jobs SET ai_status='success' WHERE report_id='daily'")
        connection.execute("""UPDATE reports SET relative_path='daily.html', filename='daily.html',
            file_size=%s, sha256=%s WHERE report_id='daily'""", (len(html), sha256(html).hexdigest()))
    monkeypatch.setattr(smtplib, "SMTP", Relay)
    return Relay, DeliveryService(settings, outbox, EmailService(settings), StaticAutomationSettings(settings))


@pytest.mark.parametrize("data,quit_code,expected", [
    (552, 421, "retry_wait"), (452, 500, "retry_wait"), (250, 421, "sent"), (None, 421, "unknown"),
])
def test_quit_cannot_reclassify_submission(relay, outbox, data, quit_code, expected):
    server, service = relay
    server.data_code, server.quit_code = data, quit_code
    assert service.process_next_email(NOW)
    saved = outbox.delivery_for_report("daily")
    assert saved["status"] == expected
    assert server.submissions == [saved["recipients"]]
    assert bool(outbox.claim_delivery((NOW + timedelta(hours=2)).isoformat())) == (data in (452, 552))


@pytest.mark.parametrize("permanent", [True, False])
def test_421_aborts_entire_envelope_before_data(relay, outbox, permanent):
    server, service = relay
    addresses = outbox.delivery_for_report("daily")["recipients"]
    if permanent:
        server.rcpt_codes[addresses[0]] = 550
    server.rcpt_codes[addresses[1]] = 421
    server.quit_code = 500
    assert service.process_next_email(NOW)
    assert server.submissions == []
    first = outbox.delivery_for_report("daily")
    assert first["status"] == "retry_wait"
    assert all(row["status"] != "accepted" for row in first["recipient_results"].values())
    expected = addresses[1:] if permanent else addresses
    assert first["recipients"] == expected
    server.rcpt_codes.clear()
    assert service.process_next_email(NOW + timedelta(hours=2))
    assert server.submissions == [expected]
    final = outbox.delivery_for_report("daily")
    assert final["message_id"] == first["message_id"]
    assert final["status"] == ("failed" if permanent else "sent")
    assert all(final["recipient_results"][addr]["status"] == "accepted" for addr in expected)


def test_login_refusal_obeys_schedule_attempt_limit_without_submitting(relay, outbox, monkeypatch):
    server, service = relay
    settings = replace(service.settings, smtp_username="reporter", smtp_password="test-only")
    service = DeliveryService(settings, outbox, EmailService(settings), StaticAutomationSettings(settings))

    def reject_login(self, user, password):
        raise smtplib.SMTPAuthenticationError(535, b"authentication denied")

    monkeypatch.setattr(server, "login", reject_login)
    for index, expected in enumerate(("retry_wait", "retry_wait", "failed")):
        now = NOW + timedelta(hours=index)
        assert service.process_next_email(now)
        delivery = outbox.delivery_for_report("daily")
        assert delivery["attempt_count"] == index + 1
        assert delivery["status"] == expected
        assert "535" in delivery["last_error"] and delivery["recipient_results"] == {}
        assert not service.process_next_email(now)
    assert not service.process_next_email(NOW + timedelta(hours=4))
    assert server.submissions == []


@pytest.mark.parametrize("outcome", ["accepted", "unknown"])
def test_previous_receipt_blocks_same_mailbox_under_an_alias(relay, outbox, outcome):
    import json

    server, service = relay
    with outbox.connect() as connection:
        connection.execute(
            "UPDATE email_deliveries SET recipient_results_json=%s WHERE report_id='daily'",
            (json.dumps({"车间 <Accepted@example.org>": {"status": outcome}}),),
        )
    assert service.process_next_email(NOW)
    saved = outbox.delivery_for_report("daily")
    assert saved["recipient_results"] == {"车间 <Accepted@example.org>": {"status": outcome}}
    assert saved["status"] == "retry_wait"
    assert server.submissions == []


def test_statistics_only_report_is_delivered_once_without_rebuilding(relay, outbox):
    server, service = relay
    with outbox.connect() as connection:
        connection.execute("UPDATE report_jobs SET ai_status='statistics_only' WHERE report_id='daily'")
    assert service.process_next_email(NOW)
    saved = outbox.delivery_for_report("daily")
    assert saved["status"] == "sent"
    assert not service.process_next_email(NOW + timedelta(hours=2))
    assert server.submissions == [saved["recipients"]]
