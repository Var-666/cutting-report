from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.database.downloads import DownloadRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.services.file_download_service import DownloadError, FileDownloadService
from app.services.file_source import HttpFileSource
from tests.site import Site

PROGRAM = dict(document_id="doc-71", version_id="v3", file_path="P1/plate.gen")


class FileResponse(BytesIO):
    status = 200

    def __init__(self, content: bytes, missing: int = 0) -> None:
        super().__init__(content)
        self.headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(content) + missing),
        }


@pytest.fixture
def catalog(site: Site) -> PostgresPdmCatalogRepository:
    catalog = PostgresPdmCatalogRepository(site.settings, site.db)
    catalog.publish(
        "shift",
        1,
        "a" * 64,
        [dict(project_id="P1", project_name="船体", ship_no="S1")],
        [dict(project_id="P1", catalog_id="D1", title="切割程序", sort_sn=1)],
        [dict(PROGRAM, project_id="P1", catalog_id="D1", document_no="A71")],
    )
    return catalog


def download_service(
    site: Site, catalog: PostgresPdmCatalogRepository, response: FileResponse
) -> FileDownloadService:
    settings = replace(site.settings, file_http_base_url="https://fo.invalid")
    opener = Mock()
    opener.open.return_value = response
    return FileDownloadService(
        settings, DownloadRepository(site.db), catalog, HttpFileSource(settings, opener=opener)
    )


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"version_id": "v1"}, id="old-version"),
        pytest.param({"file_path": "P1/other.gen"}, id="moved-file"),
    ],
)
def test_stale_selection_is_rejected_before_transfer(
    site: Site,
    catalog: PostgresPdmCatalogRepository,
    change: dict,
) -> None:
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    with pytest.raises(DownloadError) as stale:
        files.download(**{**PROGRAM, **change}, user=site.account("manager", "admin"))
    assert stale.value.status_code == 409
    files.source.opener.open.assert_not_called()


def test_saved_program_is_verified_again_before_dispatch(
    site: Site,
    catalog: PostgresPdmCatalogRepository,
) -> None:
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    operator = site.account("manager", "admin")
    saved = files.download(**PROGRAM, user=operator)
    request = files.source.opener.open.call_args.args[0]
    url = urlsplit(request.full_url)
    assert url.path == "/FOWebApi/api/FO/FilePreView"
    assert parse_qs(url.query) == {
        "filepath": [r"P1\plate.gen"],
        "contentType": ["application/octet-stream"],
    }
    record, path = files.local_file(saved["download_id"])
    assert record["created_by_id"] == operator["user_id"]
    assert path.name == "A71.gen" and path.read_bytes() == b"G01 X10"
    path.write_bytes(b"G01 X90")
    with pytest.raises(DownloadError) as changed:
        files.local_file(saved["download_id"])
    assert changed.value.status_code == 409


@pytest.mark.parametrize(
    "payload,missing",
    [
        pytest.param(b"<html>login</html>", 0, id="login-as-binary"),
        pytest.param(b'{"IsSuccess":false}', 0, id="fo-error-as-binary"),
        pytest.param(b"G01", 64, id="truncated-program"),
        pytest.param(b"", 0, id="empty-file"),
    ],
)
def test_failed_file_transfer_leaves_an_audit_record_but_no_program(
    site: Site,
    catalog: PostgresPdmCatalogRepository,
    payload: bytes,
    missing: int,
) -> None:
    files = download_service(site, catalog, FileResponse(payload, missing))
    with pytest.raises(DownloadError) as error:
        files.download(**PROGRAM, user=site.account("manager", "admin"))
    assert error.value.status_code == 502
    download = DownloadRepository(site.db).get(error.value.download_id)
    assert download["status"] == "failed"
    assert not (site.settings.cutting_downloads_dir / download["download_id"]).exists()
