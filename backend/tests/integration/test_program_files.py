from dataclasses import replace
import hashlib
import json

import httpx
from io import BytesIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.database.downloads import DownloadRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.services.file_download_service import DownloadError, FileDownloadService
from app.modules.dispatch.repository import DispatchRepository
from app.modules.dispatch.service import CuttingDispatchService, DispatchConflictError, CuttingDispatchError
from app.services.file_source import DisabledFileSource, HttpFileSource, MockFileSource
from app.modules.pdm.catalog import update_catalog_files
from app.modules.pdm.catalog_contracts import PdmCatalogFilesRequest
from app.modules.dispatch.magic_box import MagicBoxClient, MagicBoxConfig, MagicBoxError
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
    publish_program(catalog, 1)
    return catalog


def publish_program(catalog, revision, **change):
    catalog.publish(
        f"shift-{revision}",
        revision,
        str(revision) * 64,
        [dict(project_id="P1", project_name="船体", ship_no="S1")],
        [dict(project_id="P1", catalog_id="D1", title="切割程序", sort_sn=1)],
        [dict(PROGRAM, project_id="P1", catalog_id="D1", document_no="A71", **change)],
    )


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
        pytest.param(b'{"success":false,"message":"File Not Found"}', 0, id="fo-not-found"),
        pytest.param(b'{"ERROR":"not found"}', 0, id="uppercase-error"),
        pytest.param(b' \r\n\t ', 0, id="whitespace"),
        pytest.param(b'\xef\xbb\xbf \n', 0, id="bom-only"),
        pytest.param(b'<!-- login --><HTML lang="en">', 0, id="login-comment"),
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


def dispatch_service(site: Site, files: FileDownloadService, uploaded: list[bytes]) -> CuttingDispatchService:
    def capture(**request):
        uploaded.append(request["file_path"].read_bytes())
        return "remote"

    client, config = Mock(), Mock()
    client.upload_task.side_effect = capture
    config.get.return_value.machine_ips = ["192.0.2.10"]
    return CuttingDispatchService(files.settings, files.pdm, DispatchRepository(site.db), files.source, files,
                                  magic_config=config, magic_client_factory=lambda _: client)


@pytest.mark.parametrize("change", [{"version_id": "v4"}, {"file_path": "P1/moved.gen"}])
@pytest.mark.parametrize("pinned", [False, True])
def test_local_catalog_change_blocks_cached_program(site: Site, catalog, change, pinned):
    operator = site.account("manager", "admin")
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    saved = files.download(**PROGRAM, user=operator)
    uploads = []
    dispatch = dispatch_service(site, files, uploads)
    order = dispatch.create_dispatch(document_id=None if pinned else PROGRAM["document_id"],
                                     download_id=saved["download_id"] if pinned else None,
                                     machine_ip="192.0.2.10", user=operator)
    publish_program(catalog, 2, **change)
    with pytest.raises(DispatchConflictError, match="版本或路径"):
        dispatch.execute_dispatch(order["dispatch_id"], user=operator)
    assert uploads == []
    fresh = dispatch.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=operator)
    assert fresh["dispatch_id"] != order["dispatch_id"]


@pytest.mark.parametrize("change", ["mock", "database", "endpoint", "same"])
def test_dispatch_only_reuses_verified_same_source_files(site: Site, catalog, change):
    operator = site.account("manager", "admin")
    old = download_service(site, catalog, FileResponse(b"G01 X10"))
    if change == "mock":
        old = FileDownloadService(old.settings, DownloadRepository(site.db), catalog, MockFileSource())
    elif change == "database":
        old.database_identity = "prior-database"
    elif change == "endpoint":
        settings = replace(old.settings, file_http_base_url="https://other.invalid")
        old = FileDownloadService(settings, DownloadRepository(site.db), catalog,
                                  HttpFileSource(settings, opener=old.source.opener))
    saved = old.download(**PROGRAM, user=operator)
    current = download_service(site, catalog, FileResponse(b"G01 X90"))
    uploads = []
    service = dispatch_service(site, current, uploads)
    if change != "same":
        with pytest.raises(CuttingDispatchError, match="来源"):
            service.create_dispatch(document_id=None, download_id=saved["download_id"],
                                    machine_ip="192.0.2.10", user=operator)
    order = service.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=operator)
    result = service.execute_dispatch(order["dispatch_id"], user=operator)
    assert result["status"] == "sent"
    assert uploads == ([b"G01 X10"] if change == "same" else [b"G01 X90"])
    assert current.source.opener.open.call_count == int(change != "same")


def test_pinned_program_from_previous_server_cannot_be_silently_replaced(site: Site, catalog):
    user = site.account("operator", "admin")
    old = download_service(site, catalog, FileResponse(b"G01 X10"))
    saved = old.download(**PROGRAM, user=user)
    uploads = []
    order = dispatch_service(site, old, uploads).create_dispatch(
        document_id=None, download_id=saved["download_id"], machine_ip="192.0.2.10", user=user,
    )
    current = download_service(site, catalog, FileResponse(b"G01 X90"))
    current.database_identity = "changed"
    dispatch = dispatch_service(site, current, uploads)
    with pytest.raises(DispatchConflictError, match="来源"):
        dispatch.execute_dispatch(order["dispatch_id"], user=user)
    assert uploads == []
    current.source.opener.open.assert_not_called()
    fresh = dispatch.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=user)
    assert fresh["dispatch_id"] != order["dispatch_id"]


def test_local_catalog_upgrade_while_downloading_stops_upload(site: Site, catalog) -> None:
    user = site.account("manager", "admin")
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    def upgrade(*args, **kwargs):
        publish_program(catalog, 2, version_id="v4")
        return FileResponse(b"G01 X90")

    files.source.opener.open.side_effect = upgrade
    uploads = []
    dispatch = dispatch_service(site, files, uploads)
    order = dispatch.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=user)
    with pytest.raises(DispatchConflictError, match="版本或路径"):
        dispatch.execute_dispatch(order["dispatch_id"], user=user)
    assert uploads == []


def test_real_order_never_pushes_simulated_program_after_reconfiguration(site: Site, catalog) -> None:
    user = site.account("manager", "admin")
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    uploads = []
    order = dispatch_service(site, files, uploads).create_dispatch(
        document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=user,
    )
    simulated = FileDownloadService(files.settings, DownloadRepository(site.db), catalog, MockFileSource())
    with pytest.raises(DispatchConflictError, match="模拟"):
        dispatch_service(site, simulated, uploads).execute_dispatch(order["dispatch_id"], user=user)
    assert uploads == []


def test_waiting_task_can_continue_after_fo_recovers(site: Site, catalog) -> None:
    user = site.account("manager", "admin")
    uploads = []
    disabled = FileDownloadService(site.settings, DownloadRepository(site.db), catalog, DisabledFileSource())
    old = dispatch_service(site, disabled, uploads)
    order = old.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=user)
    assert order["status"] == "waiting_source" and not order["can_execute"]
    with pytest.raises(DispatchConflictError):
        old.execute_dispatch(order["dispatch_id"], user=user)
    service = dispatch_service(site, download_service(site, catalog, FileResponse(b"G01 X10")), uploads)
    assert service.get_dispatch(order["dispatch_id"])["can_execute"]
    assert service.execute_dispatch(order["dispatch_id"], user=user)["status"] == "sent"
    assert uploads == [b"G01 X10"]


@pytest.mark.parametrize("changed", [True, False])
@pytest.mark.parametrize("pre_revision_identity", [True, False])
def test_legacy_program_is_refetched_and_compared_before_upload(site: Site, catalog, changed, pre_revision_identity) -> None:
    user = site.account("manager", "admin")
    files = download_service(site, catalog, FileResponse(b"G01 X10"))
    saved = files.download(**PROGRAM, user=user)
    uploads = []
    dispatch = dispatch_service(site, files, uploads)
    order = dispatch.create_dispatch(document_id=None, download_id=saved["download_id"],
                                     machine_ip="192.0.2.10", user=user)
    record = files.repository.get(saved["download_id"])
    if pre_revision_identity:
        scope = ("postgres", "", "http", "https://fo.invalid")
        record["source_identity"] = hashlib.sha256(json.dumps(scope).encode()).hexdigest()
    else:
        record.pop("source_identity")
    files.repository.save(record)
    files.source.opener.open.return_value = FileResponse(b"G01 X90" if changed else b"G01 X10")
    if changed:
        with pytest.raises(DispatchConflictError, match="内容已变化"):
            dispatch.execute_dispatch(order["dispatch_id"], user=user)
        assert uploads == []
    else:
        result = dispatch.execute_dispatch(order["dispatch_id"], user=user)
        assert result["download_id"] != saved["download_id"]
        assert uploads == [b"G01 X10"]
    assert files.source.opener.open.call_count == 2


@pytest.mark.parametrize("legacy", [False, True], ids=["published", "migrated-revision-zero"])
def test_reused_version_never_reactivates_old_download_or_order(site: Site, catalog, legacy: bool):
    if legacy:
        with site.db.connect() as connection:
            connection.execute("UPDATE pdm_catalog_files SET catalog_revision=0 WHERE document_id=%s",
                               (PROGRAM["document_id"],))
    user = site.account("operator", "admin")
    old = download_service(site, catalog, FileResponse(b"OLD-FILE"))
    saved = old.download(**PROGRAM, user=user)
    current = download_service(site, catalog, FileResponse(b"NEW-FILE"))
    uploads = []
    dispatch = dispatch_service(site, current, uploads)
    options = dict(machine_ip="192.0.2.10", user=user)
    order = dispatch.create_dispatch(document_id=PROGRAM["document_id"], **options)
    for before, after in [("v3", "v4"), ("v4", "v3")]:
        change = PdmCatalogFilesRequest.model_validate(dict(request_id="change-" + after, files=[
            dict(operation="update", project_id="P1", document_id=PROGRAM["document_id"],
                 old_version_id=before, new_version_id=after, file_path=PROGRAM["file_path"])
        ]))
        update_catalog_files(catalog, change)
    with pytest.raises(DispatchConflictError, match="版本"):
        dispatch.execute_dispatch(order["dispatch_id"], user=user)
    with pytest.raises(CuttingDispatchError):
        dispatch.create_dispatch(document_id=None, download_id=saved["download_id"], **options)
    fresh, _ = current.get_or_download(**PROGRAM, user=user)
    update_catalog_files(catalog, change)
    order = dispatch.create_dispatch(document_id=PROGRAM["document_id"], **options)
    dispatch.execute_dispatch(order["dispatch_id"], user=user)
    assert fresh["download_id"] != saved["download_id"]
    assert uploads == [b"NEW-FILE"]
    assert current.source.opener.open.call_count == 1


def test_invalid_cached_response_with_matching_hash_is_refetched(site: Site, catalog):
    user = site.account("operator", "admin")
    files = download_service(site, catalog, FileResponse(b"old"))
    saved = files.download(**PROGRAM, user=user)
    record, path = files.local_file(saved["download_id"])
    error = b'{"success":false}'
    path.write_bytes(error)
    record.update(size=len(error), sha256=hashlib.sha256(error).hexdigest())
    files.repository.save(record)
    valid = b'{"success":true,"message":"OK","program":"G01"}'
    current = download_service(site, catalog, FileResponse(valid))
    item, path = current.get_or_download(**PROGRAM, user=user)
    assert item["download_id"] != saved["download_id"] and path.read_bytes() == valid


def test_replaced_cache_after_verification_never_reaches_machine(site: Site, catalog):
    user = site.account("operator", "admin")
    files = download_service(site, catalog, FileResponse(b"CORRECT"))
    saved = files.download(**PROGRAM, user=user)
    _, path = files.local_file(saved["download_id"])

    def respond(request):
        assert request.url.path == "/api/time"
        path.write_bytes(b"CHANGED")
        return httpx.Response(200, json={"status": 0, "data": "2026-12-22 09:00:00"})

    dispatch = dispatch_service(site, files, [])
    client = MagicBoxClient(MagicBoxConfig("http://magic.invalid", "token", "secret"),
                            transport=httpx.MockTransport(respond))
    dispatch.magic_client_factory = lambda _: client
    order = dispatch.create_dispatch(document_id=PROGRAM["document_id"], machine_ip="192.0.2.10", user=user)
    with pytest.raises(MagicBoxError, match="内容已变化") as error:
        dispatch.execute_dispatch(order["dispatch_id"], user=user)
    assert not error.value.outcome_unknown
    assert DispatchRepository(site.db).get(order["dispatch_id"])["stage"] == "upload_failed"
