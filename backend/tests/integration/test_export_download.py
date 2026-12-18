from datetime import datetime
from hashlib import sha256

import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.reports.repository import MetadataRepository
from tests.site import PASSWORD, SHANGHAI, Site


def test_partial_read_preserves_export_until_complete_pdf_delivery(site: Site) -> None:
    site.account("manager", "admin")
    reports = MetadataRepository(site.db, device_id="Cutter01")
    now = datetime.now(SHANGHAI).isoformat(timespec="seconds")
    with TestClient(create_app(site.deployment)) as client:
        client.post(
            "/api/v1/auth/login", json={"username": "manager", "password": PASSWORD}
        ).raise_for_status()
        created = client.post("/api/v1/reports?device_id=Cutter01", json={"report_date": "2026-10-08"})
        created.raise_for_status()
        task = created.json()["data"]
        report_id = task["report_id"]
        download = f"/api/v1/reports/{report_id}/download?device_id=Cutter01"
        reports.claim_next_job(now)
        path = site.settings.reports_dir / f"{report_id}.html"
        content = b"<!DOCTYPE html><html><body>OP-027: 12.50 m</body></html>"
        path.write_bytes(content)
        reports.save_report(
            report_id=report_id,
            filename="shift.html",
            relative_path=path.name,
            file_size=len(content),
            sha256=sha256(content).hexdigest(),
            task_count=1,
            generated_at=now,
            system_version="1",
        )
        reports.update_status(report_id, "completed", "完成", finished_at=now)

        partial = client.get(download, headers={"Range": "bytes=0-14"})
        assert partial.status_code == 206
        assert partial.content == b"<!DOCTYPE html>"
        assert path.is_file() and reports.get_job(report_id) is not None

        pdf = client.get(download + "&format=pdf")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert "shift.pdf" in pdf.headers["content-disposition"]
        with pdfium.PdfDocument(pdf.content) as document:
            text = document[0].get_textpage().get_text_bounded()
            assert "OP-027: 12.50 m" in text
        assert client.get(task["status_url"]).status_code == 404
        assert not list(path.parent.glob(f"{report_id}*"))
