from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.database.pdm_catalog import (
    CatalogSnapshotConflict,
    CatalogSnapshotOmission,
    PostgresPdmCatalogRepository,
)
from app.main import create_app
from app.modules.cutting.pdm_catalog import publish_catalog_snapshot
from app.modules.cutting.pdm_catalog_contracts import PdmCatalogSnapshotRequest
from app.modules.dispatch.repository import DispatchRepository
from tests.site import Site

INCREMENT_API = "/api/v1/integrations/pdm/files"


def snapshot():
    return {
        "snapshot_id": "pdm-18",
        "revision": 18,
        "projects": [
            {
                "project_id": "P001",
                "project_name": "Alpha",
                "ship_no": "CMIP-F001",
                "state": "生效",
                "catalogs": [
                    {"catalog_id": "C2", "parent_id": "C1", "title": "GEN", "catalog_type": "2"},
                    {"catalog_id": "C1", "parent_id": None, "title": "Hull"},
                ],
                "files": [
                    {
                        "document_id": "D001",
                        "catalog_id": "C2",
                        "document_no": "S301C160A601.gen",
                        "version_id": "V1",
                        "file_path": "P001/GEN/file_A.gen",
                        "physical_file_id": "F1",
                        "physical_version_no": "10",
                        "operator_job_no": "00125",
                        "operate_time": "2026-11-24T09:00:00",
                    }
                ],
            },
            {"project_id": "P002", "project_name": "Beta", "ship_no": None, "catalogs": [], "files": []},
        ],
    }


def new_file(document_id="D003", project_id="P001", path="Hull/GEN/新增"):
    return {
        "operation": "create",
        "project_id": project_id,
        "document_id": document_id,
        "document_no": f"{document_id}.gen",
        "catalog_path": f"Alpha/{path}",
        "new_version_id": "generated-id",
        "ship_no": "CMIP-F001",
        "version": "V",
        "file_path": "P001/GEN/file_A.gen",
    }


def incremental_update(**details):
    return {
        "request_id": "pdm-update-19",
        "files": [
            {
                "operation": "update",
                "project_id": "P001",
                "document_id": "D001",
                "old_version_id": "V1",
                "new_version_id": "V2",
                "version": "V1",
                "file_path": "P001/GEN/file_B.gen",
                **details,
            },
        ],
    }


@pytest.fixture
def catalog(site: Site):
    repository = PostgresPdmCatalogRepository(site.settings, site.db)
    publish_catalog_snapshot(repository, PdmCatalogSnapshotRequest.model_validate(snapshot()))
    return repository


def test_snapshot_cannot_overwrite_newer_files_or_silently_remove_them(catalog):
    body = snapshot()
    body.update(snapshot_id="older", revision=17)
    body["projects"][0]["files"][0]["version_id"] = "old"
    with pytest.raises(CatalogSnapshotConflict):
        publish_catalog_snapshot(catalog, PdmCatalogSnapshotRequest.model_validate(body))
    body.update(snapshot_id="incomplete", revision=19)
    body["projects"][0]["files"] = []
    with pytest.raises(CatalogSnapshotOmission):
        publish_catalog_snapshot(catalog, PdmCatalogSnapshotRequest.model_validate(body))
    assert catalog.get_file("D001")["version_id"] == "V1"


def test_mixed_update_is_atomic_and_request_id_only_replays_identical_payloads(site: Site, catalog):
    update = incremental_update(operator="李平", operator_job_no=None)
    update["files"].extend([new_file(), new_file("D004")])
    with TestClient(create_app(site.deployment)) as client:

        def patch(payload):
            return client.patch(INCREMENT_API, json=payload)

        invalid = deepcopy(update)
        invalid["files"][0]["old_version_id"] = "wrong"
        conflict = patch(invalid)
        assert conflict.status_code == 409 and conflict.json()["detail"] == "FILE_VERSION_CONFLICT:D001"
        assert catalog.get_file("D001")["version_id"] == "V1"
        assert catalog.get_file("D003") is None
        assert not any(directory["title"] == "新增" for directory in catalog.list_catalogs("P001"))
        receipt = {"request_id": "pdm-update-19", "created_count": 2, "updated_count": 1}
        assert patch(update).json()["data"] == receipt
        assert patch(update).json()["data"] == receipt
        changed = deepcopy(update)
        changed["files"][0]["new_version_id"] = "V3"
        assert patch(changed).status_code == 409
        file = catalog.get_file("D001")
        assert (file["version_id"], file["file_path"]) == ("V2", "P001/GEN/file_B.gen")
        assert file["physical_file_id"] is None and file["physical_version_no"] is None
        assert file["operator"] == "李平" and file["operator_job_no"] is None
        created = catalog.get_file("D003")
        assert created["catalog_id"] == catalog.get_file("D004")["catalog_id"]
        assert (created["catalog_title"], created["catalog_parent_id"]) == ("新增", "C2")


@pytest.mark.parametrize(
    "status,stage,reason",
    [
        ("pushing", "uploading", "OLD_DISPATCH_ACTIVE"),
        ("push_failed", "upload_unknown", "OLD_DISPATCH_UNCONFIRMED"),
    ],
)
def test_old_version_in_flight_blocks_replacement(site: Site, catalog, status, stage, reason):
    with TestClient(create_app(site.deployment)) as client:
        DispatchRepository(site.db).create(
            dict(
                document_id="D001",
                version_id="V1",
                project_id="P001",
                document_no="S301C160A601.gen",
                relative_path="P001/GEN/file_A.gen",
                quantity=1,
                machine_ip="192.0.2.10",
                source_mode="sqlserver",
                status=status,
                stage=stage,
            ),
            user=site.account("admin", "admin"),
            now="2026-11-24T10:00:00+08:00",
        )
        response = client.patch(INCREMENT_API, json=incremental_update())
        assert response.status_code == 409 and response.json()["detail"] == f"{reason}:D001"
        assert catalog.get_file("D001")["version_id"] == "V1"
