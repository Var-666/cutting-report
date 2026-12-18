from contextlib import closing
from hashlib import sha256

import pypdfium2 as pdfium

from app.config import Settings
from app.modules.reports.pdf import PdfService
from app.modules.reports.service import ReportService


def test_email_uses_only_the_archived_summary_and_leaves_full_pdf_intact(tmp_path):
    template = ReportService(Settings(project_root=tmp_path)).environment.from_string("""
        <html><body>
        {% from 'report_analysis.html.j2' import email_summary %}
        {{ email_summary(analysis, 'WORKSHOP') }}
        <main>FULL-RECORD-123</main></body></html>""")
    display = dict(scope=dict(period_start="2026-08-18", period_end="2026-08-18", line_name="LINE-A"),
                   headline="HEADLINE <script>throw 0</script>", notices=[],
                   production_comparison="100.0 m +20.0%\n00:04:30 -10.0%",
                   metric_cards=[dict(label="TASKS", display_value="105", status="normal")],
                   findings=[dict(candidate_id=name, title=name, detail="Details.")
                             for name in ("FIRST", "SECOND", "THIRD")],
                   actions=[dict(candidate_id="THIRD", title="THIRD-ACTION", detail="THIRD-ACTION")])
    path = tmp_path / "archive.html"
    path.write_text(template.render(analysis=dict(mode="model", status="success", display=display)), encoding="utf-8")
    digest = sha256(path.read_bytes()).hexdigest()

    def pdf_text(email: bool) -> str:
        pdf = tmp_path / ("email.pdf" if email else "report.pdf")
        PdfService._render_with_playwright(path, pdf, email=email)
        with pdfium.PdfDocument(pdf) as document, closing(document[0]) as page, closing(page.get_textpage()) as text:
            return text.get_text_bounded()

    body = pdf_text(True)
    assert all(word in body for word in ("LINE-A", "HEADLINE", "105", "FIRST", "SECOND", "+20.0%", "00:04:30", "-10.0%"))
    assert "THIRD" not in body and "FULL-RECORD-123" not in body
    full = pdf_text(False)
    assert "FULL-RECORD-123" in full and "HEADLINE" not in full
    assert sha256(path.read_bytes()).hexdigest() == digest

    display["findings"][0] = dict(candidate_id="C_production", title="DUPLICATE", detail="Details.")
    path.write_text(template.render(analysis=dict(mode="model", status="success", display=display)), encoding="utf-8")
    body = pdf_text(True)
    assert "DUPLICATE" not in body and "SECOND" in body and "THIRD-ACTION" in body
