"""Exercise the embedded report in both full and restricted mail readers."""

import base64
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from app.config import Settings
from app.modules.automation.email import EmailDeliveryFailure, EmailService
from app.modules.reports.pdf import PdfService


def test_email_includes_full_report_through_footer_and_original_html(tmp_path: Path) -> None:
    # The archived summary is short. Only the full report has the blue header and red footer.
    archive = tmp_path / "report.html"
    original = (
        '<!doctype html><title>生产综合报表</title>'
        '<template id="report-email-summary"><h1>仅摘要</h1></template>'
        '<main class="industrial-document"><header style="height:40px;background:blue"></header>'
        '<section style="height:3100px">分时趋势与待核查任务</section>'
        '<footer style="height:40px;background:red">生成时间</footer></main>'
    ).encode()
    archive.write_bytes(original)
    settings = Settings(project_root=tmp_path, smtp_enabled=True, smtp_host="relay.invalid",
                        smtp_from_email="sender@example.org", smtp_use_tls=False)
    delivery = dict(recipients=["reader@example.org"], subject="日报", schedule_name="日报",
                    report_date="2026-12-21", message_body="明细请看附件", filename=archive.name, ai_status="statistics_only",
                    sha256=sha256(original).hexdigest())
    with patch("smtplib.SMTP") as smtp:
        relay = smtp.return_value.__enter__.return_value
        relay.send_message.return_value = {}
        EmailService(settings).send(delivery, original, report_path=archive)
        sent = relay.send_message.call_args.args[0].as_bytes(policy=policy.SMTP)

    message = BytesParser(policy=policy.default).parsebytes(sent)
    attachment, = message.iter_attachments()
    assert attachment.get_filename() == archive.name
    assert attachment.get_payload(decode=True) == original
    body = message.get_body(preferencelist=("html",)).get_content()
    assert body.index("明细请看附件") < body.index("智能分析暂不可用") < body.index("<img")
    images = {part["Content-ID"].strip("<>"): part.get_payload(decode=True)
              for part in message.walk() if part.get_content_type() == "image/png"}
    strips = [images[src.split('"', 1)[0]] for src in body.split('src="cid:')[1:]]
    assert len(strips) == len(images) >= 2
    with Image.open(BytesIO(strips[0])) as first, Image.open(BytesIO(strips[-1])) as last:
        assert first.getpixel((first.width // 2, 25))[:3] == (0, 0, 255)
        assert last.getpixel((last.width // 2, last.height - 25))[:3] == (255, 0, 0)


def test_report_strips_fit_reading_pane_even_without_inline_styles(tmp_path: Path) -> None:
    archive = tmp_path / "report.html"
    archive.write_text(
        '<!doctype html><title>生产综合报表</title>'
        '<main style="height:3100px;border-top:8px solid blue;border-bottom:8px solid red">'
        '<h1>切割任务与用时统计</h1><p>建议跟进</p></main>',
        encoding="utf-8",
    )
    report = PdfService().render_email(archive)
    html = report.html
    assert len(report.images) >= 2
    for cid, image in report.images.items():
        html = html.replace(f"cid:{cid}", "data:image/png;base64," + base64.b64encode(image).decode())

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html)
            page.evaluate("Promise.all([...document.images].map(img => img.decode()))")
            for stripped in (False, True):
                if stripped:
                    page.evaluate("document.querySelectorAll('[style]').forEach(el => el.removeAttribute('style'))")
                for width in (1440, 1110, 640, 360):
                    page.set_viewport_size({"width": width, "height": 760})
                    strips = page.locator("img").evaluate_all("""images => images.map(img => {
                        const {left, right, width, height, top, bottom} = img.getBoundingClientRect()
                        return {left, right, width, height, top, bottom, ratio: img.naturalHeight / img.naturalWidth}
                    })""")
                    assert len(strips) == len(report.images)
                    for strip in strips:
                        assert 0 <= strip["left"] < strip["right"] <= width, (width, stripped, strip)
                        assert abs(strip["height"] - strip["width"] * strip["ratio"]) <= 1
                    if not stripped:
                        assert strips[0]["width"] <= 1120
                        for previous, following in zip(strips, strips[1:]):
                            assert abs(previous["bottom"] - following["top"]) <= 1
        finally:
            browser.close()


def test_image_failure_retries_before_attachment_only_and_respects_no_attachment(tmp_path: Path) -> None:
    original = b"<main>data</main><script>throw Error('chart failed')</script>"
    path = tmp_path / "report.html"
    path.write_bytes(original)
    settings = Settings(project_root=tmp_path, smtp_enabled=True, smtp_host="relay.invalid",
                        smtp_from_email="sender@example.org", smtp_use_tls=False)
    delivery = dict(recipients=["reader@example.org"], subject="日报", schedule_name="日报",
                    report_date="2026-12-21", filename=path.name, attempt_count=1, max_attempts=2)
    service = EmailService(settings, pdf_service=PdfService())
    with patch("smtplib.SMTP") as smtp:
        relay = smtp.return_value.__enter__.return_value
        relay.send_message.return_value = {}
        with pytest.raises(EmailDeliveryFailure):
            service.send(delivery, original, report_path=path)
        delivery["attempt_count"] = 2
        with pytest.raises(EmailDeliveryFailure):
            service.send(delivery, None, report_path=path)
        relay.send_message.assert_not_called()
        service.send(delivery, original, report_path=path)
        message = relay.send_message.call_args.args[0]
    assert "图片生成失败" in message.get_body().get_content()
    attachment, = message.iter_attachments()
    assert attachment.get_payload(decode=True) == original
