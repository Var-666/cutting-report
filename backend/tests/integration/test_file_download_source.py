from dataclasses import replace
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
import pytest
from app.modules.pdm.repository import SqlServerPdmRepository
from app.services.file_download_service import DownloadError, download_filename
from app.services.file_source import HttpFileSource, normalize_relative_path


from tests.file_download_fixtures import ADMIN
from tests.file_download_fixtures import Opener
from tests.file_download_fixtures import make_service
from tests.file_download_fixtures import settings


def test_http_query_encodes_path_and_has_separate_optional_auth(tmp_path, state_database):
    cfg = replace(settings, file_http_base_url="http://files.internal:8800", file_http_authorization="Bearer file-only", file_http_cookie="file-session=test")
    opener = Opener()
    HttpFileSource(cfg, opener=opener).download(r"Root\2026-08-25\中文 空格.gen", tmp_path / "download.part")
    request = opener.requests[0]
    assert parse_qs(urlsplit(request.full_url).query) == {"filepath": [r"Root\2026-08-25\中文 空格.gen"], "contentType": ["application/octet-stream"]}
    assert request.headers["Authorization"] == "Bearer file-only"
    assert request.headers["Cookie"] == "file-session=test"
    assert "file-only" not in repr(cfg)


@pytest.mark.parametrize("path", ["../x.gen", r"D:\secret.gen", "%2e%2e/secret.gen", "Root/a\r\n.gen", "Root/a.gen:secret", "Root/.. /x.gen"])
def test_source_rejects_unsafe_paths(path):
    with pytest.raises(ValueError):
        normalize_relative_path(path)


@pytest.mark.parametrize("base", ["file:///etc", "http://user:pass@files", "http://files?secret=x", "http://files/path", "http://files/#fragment"])
def test_http_configuration_rejects_unsafe_endpoint(base):
    cfg = replace(settings, file_http_base_url=base)
    assert HttpFileSource(cfg).status()["enabled"] is False


@pytest.mark.parametrize("content,headers,status", [
    (b"", {"Content-Type": "application/octet-stream", "Content-Length": "0"}, 200),
    (b"x", {"Content-Type": "application/json"}, 200),
    (b"x", {"Content-Type": "text/html"}, 200),
    (b"x", {"Content-Type": "application/octet-stream", "Content-Length": "100"}, 200),
    (b"x" * 1025, {"Content-Type": "application/octet-stream"}, 200),
    (b"x", {"Content-Type": "application/octet-stream", "Content-Length": "2048"}, 200),
    (b"x", {"Content-Type": "application/octet-stream", "Content-Encoding": "gzip"}, 200),
    (b"partial", {"Content-Type": "application/octet-stream"}, 206),
    (b'{"IsSuccess":false,"Message":"bad"}', {"Content-Type": "application/octet-stream"}, 200),
    (b"<html>login</html>", {"Content-Type": "application/octet-stream"}, 200),
])
def test_failed_download_not_published_and_partial_is_cleaned(tmp_path, state_database, content, headers, status):
    service, payload = make_service(tmp_path, state_database)
    service.source.opener = Opener(content, headers, status)
    with pytest.raises(DownloadError) as error:
        service.download(**payload, user=ADMIN)
    record = service.public(service.repository.get(error.value.download_id))
    assert record["status"] == "failed" and not record["available"]
    assert not list(service.settings.cutting_downloads_dir.rglob("*.part"))
    with pytest.raises(DownloadError):
        service.local_file(record["download_id"])


@pytest.mark.parametrize("code", [301, 302, 401, 403, 404, 500])
def test_http_errors_hide_credentials_and_remote_body(tmp_path, state_database, code):
    service, payload = make_service(tmp_path, state_database)
    service.source.opener = Opener(error=HTTPError("http://files/?secret=do-not-log", code, "remote-secret", {}, BytesIO(b"private body")))
    with pytest.raises(DownloadError) as error:
        service.download(**payload, user=ADMIN)
    assert "secret" not in str(error.value)
    assert "private" not in str(service.repository.get(error.value.download_id))


def test_connection_failure_safe_message(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    service.source.opener = Opener(error=URLError("secret in remote URL"))
    with pytest.raises(DownloadError) as error:
        service.download(**payload, user=ADMIN)
    assert "secret" not in str(error.value)


def test_names_and_separate_downloads_persist_without_overwrite(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    first = service.download(**payload, user=ADMIN)
    second = service.download(**payload, user=ADMIN)
    assert first["filename"] == "f7e50f62-d508-430e-8309-8bf309568095.GEN"
    assert "版本-" not in first["filename"]
    assert first["filename"] == second["filename"]
    assert first["download_id"] != second["download_id"]
    assert first["sha256"] == second["sha256"] and first["size"] == 9
    assert first["project_name"] == "扬州切割联调项目"
    assert first["ship_no"] == "CMYZ0177"
    assert first["pbs_info"] == "PK-707C1"
    assert first["catalog_id"] == "CAT-GEN"
    assert [node["title"] for node in first["catalog_path"]] == ["船体专业", "PK-707C1", "GEN切割文件"]
    record, local = service.local_file(first["download_id"])
    assert local.is_relative_to(service.settings.cutting_downloads_dir)
    assert local.read_bytes() == b"GEN DATA\n"
    _, second_path = service.local_file(second["download_id"])
    assert second_path != local
    assert second_path.read_bytes() == b"GEN DATA\n"
    service.source.enabled = False
    assert service.local_file(first["download_id"])[1].exists()


def test_pushed_copy_is_deleted_and_the_same_version_can_be_downloaded_again(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    first = service.download(**payload, user=ADMIN)
    _record, first_path = service.local_file(first["download_id"])

    cleanup = service.delete_after_push(
        first["download_id"],
        dispatch_id="dispatch-test-1",
    )

    assert cleanup == {"deleted": True, "already_deleted": False, "error": None}
    assert not first_path.exists()
    stored = service.repository.get(first["download_id"])
    assert stored["cleanup_reason"] == "pushed"
    assert stored["cleanup_dispatch_id"] == "dispatch-test-1"
    assert service.public(stored)["status_label"] == "已推送清理"
    with pytest.raises(DownloadError, match="推送成功后删除"):
        service.local_file(first["download_id"])

    repeated = service.download(**payload, user=ADMIN)
    assert repeated["download_id"] != first["download_id"]
    assert service.local_file(repeated["download_id"])[1].is_file()


def test_filename_sanitizes_windows_names_and_limits_utf8():
    assert download_filename("板件A.GEN", "A.2", "Root/a.gen") == "板件A.GEN"
    assert download_filename("CMYZ0136-PEBC231S-AT01", "V", "Root/source.pdf") == "CMYZ0136-PEBC231S-AT01.pdf"
    assert download_filename("板件.NC-toolpath", "V", "Root/source.NC") == "板件.NC-toolpath"
    assert download_filename("板件", "V", "Root/source.NC-toolpath") == "板件.NC-toolpath"
    assert download_filename("CON", "1", "Root/a.gen").startswith("_CON")
    assert download_filename("板件.CON", "1", "Root/a.CON") == "板件.CON"
    name = download_filename("文件" * 100 + ".gen", "版本" * 100, "Root/a.gen")
    assert len(name.encode()) <= 240
    assert name.endswith(".gen")
    assert download_filename("a" * 109 + ".NC", "V", "Root/source.bin").endswith(".NC")
    assert download_filename("a" * 108 + ".NRP2", "V", "Root/source.bin").endswith(".NRP2")
    assert download_filename("文件" * 100 + "A.gen", "V", "Root/a.gen") != name
    name = download_filename('../x\\bad\r\n".gen', "A/B", "Root/a.gen")
    assert all(char not in name for char in '/\\\r\n"')


@pytest.mark.parametrize("changed", ["version", "path"])
def test_stale_selection_does_not_fetch(tmp_path, state_database, changed, monkeypatch):
    service, payload = make_service(tmp_path, state_database)
    raw = dict(service.pdm.get_file(payload["document_id"]))
    if changed == "version":
        raw["version_id"] = "new-version"
    elif changed == "path":
        raw["file_path"] = "Root/new.gen"
    monkeypatch.setattr(service.pdm, "get_file", lambda _: raw)
    with pytest.raises(DownloadError) as error:
        service.download(**payload, user=ADMIN)
    assert error.value.status_code == 409
    assert not service.source.opener.requests


def test_multiple_physical_history_rows_can_save_selected_current_path(tmp_path, state_database, monkeypatch):
    service, payload = make_service(tmp_path, state_database)
    raw = dict(service.pdm.get_file(payload["document_id"]))
    raw["physical_file_count"] = 3
    monkeypatch.setattr(service.pdm, "get_file", lambda _: raw)

    result = service.download(**payload, user=ADMIN)

    assert result["status"] == "downloaded"
    assert len(service.source.opener.requests) == 1


def test_real_service_cannot_download_mock_pdm_paths(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    service.pdm.mode = "mock"
    with pytest.raises(DownloadError):
        service.download(**payload, user=ADMIN)
    assert not service.source.opener.requests


def test_strict_version_mapping_query():
    assert "f.VersionID = a.VersionID OR (f.VersionID IS NULL AND a.VersionID IS NULL)" in SqlServerPdmRepository.FILE_FROM
    assert "COUNT(*) OVER ()" in SqlServerPdmRepository.FILE_FROM
    assert "CASE WHEN f.VersionID" not in SqlServerPdmRepository.FILE_FROM
    assert "f.FileName" in SqlServerPdmRepository.FILE_FROM
    assert "f.VersionCode" in SqlServerPdmRepository.FILE_FROM
    assert "c.ClassificationType AS classification_type" in SqlServerPdmRepository.FILE_COLUMNS


def test_missing_or_modified_local_file_not_served(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    result = service.download(**payload, user=ADMIN)
    _, path = service.local_file(result["download_id"])
    path.write_bytes(b"EVIL DATA")
    with pytest.raises(DownloadError, match="校验失败"):
        service.local_file(result["download_id"])
    path.unlink()
    assert service.public(service.repository.get(result["download_id"]))["available"] is False
