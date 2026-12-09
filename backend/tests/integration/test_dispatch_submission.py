from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from app.modules.cutting.dispatch import (
    DuplicateDispatchError,
    standard_instruction_parameters,
)
from app.modules.cutting.dispatch_repository import DispatchRepository
from app.services.file_download_service import DownloadError
from app.services.file_source import MockFileSource
from tests.dispatch_fixtures import RecordingMagicClient
from tests.dispatch_fixtures import dispatch_service as _service
from tests.dispatch_fixtures import push_service as _push_service


def test_saving_dispatch_is_persistent_but_does_not_download(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)

    item = service.create_dispatch(
        document_id="F1A0796D-7118-4E37-8F69-B6D917BD6456",
        machine_ip="10.1.133.196",
        material="AH36",
        thickness=12.0,
        quantity=2,
        user=admin,
    )

    assert item["status"] == "waiting_source"
    assert item["status_label"] == "等待文件服务"
    assert item["source_mode"] == "disabled"
    assert dispatches.get(item["dispatch_id"])["document_no"].endswith(".GEN")

    with pytest.raises(DuplicateDispatchError):
        service.create_dispatch(
            document_id="F1A0796D-7118-4E37-8F69-B6D917BD6456",
            machine_ip="10.1.133.196",
            material=None,
            thickness=None,
            quantity=1,
            user=admin,
        )


def test_concurrent_duplicate_dispatch_creation_is_atomic(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    ready = Barrier(2)

    def create() -> tuple[str, str]:
        ready.wait(timeout=5)
        try:
            item = service.create_dispatch(
                document_id="F1A0796D-7118-4E37-8F69-B6D917BD6456",
                machine_ip="10.1.133.196",
                material="AH36",
                thickness=12.0,
                quantity=1,
                user=admin,
            )
            return "created", item["dispatch_id"]
        except DuplicateDispatchError as exc:
            return "duplicate", exc.dispatch["dispatch_id"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: create(), range(2)))

    assert sorted(status for status, _dispatch_id in results) == [
        "created",
        "duplicate",
    ]
    assert len({dispatch_id for _status, dispatch_id in results}) == 1
    items, total = dispatches.list(page=1, page_size=10)
    assert total == 1
    assert items[0]["dispatch_id"] == results[0][1]


@pytest.mark.parametrize("suffix", [".GEN", ".gen", ".TXT", ".txt", ".NC", ".dxf", ".PDF", ""])
def test_create_dispatch_accepts_any_file_extension(state_database, tmp_path: Path, suffix: str) -> None:
    service, _dispatches, admin = _service(state_database, tmp_path)
    file = service.pdm.files[0]
    file["document_no"] = f"cutting-task{suffix}"
    file["file_path"] = f"CMYZ0177\\PK-707C1\\cutting-task{suffix}"

    item = service.create_dispatch(
        document_id=file["document_id"],
        machine_ip="10.1.133.196",
        material=None,
        thickness=None,
        quantity=1,
        user=admin,
    )

    assert item["document_no"] == f"cutting-task{suffix}"


def test_enabled_mock_source_creates_ready_task_and_state_transition(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path, MockFileSource())
    item = service.create_dispatch(
        document_id="F1A0796D-7118-4E37-8F69-B6D917BD6456",
        machine_ip="10.1.133.197",
        material=None,
        thickness=None,
        quantity=1,
        user=admin,
    )

    assert item["status"] == "ready"
    downloading = dispatches.transition(
        item["dispatch_id"],
        expected={"ready"},
        status="downloading",
        now="2026-08-28T09:01:00+08:00",
    )
    assert downloading["status"] == "downloading"
    assert (
        dispatches.transition(
            item["dispatch_id"],
            expected={"ready"},
            status="downloaded",
            now="2026-08-28T09:02:00+08:00",
        )
        is None
    )


def test_real_push_combines_ship_segment_and_uploaded_filename_in_task_name(state_database, tmp_path: Path):
    client = RecordingMagicClient()
    service, dispatches, admin = _push_service(state_database, tmp_path, client)
    draft = service.create_dispatch(
        document_id="F1A0796D-7118-4E37-8F69-B6D917BD6456",
        machine_ip="10.1.133.197",
        material="AH36",
        thickness=12,
        quantity=2,
        user=admin,
    )

    sent = service.execute_dispatch(draft["dispatch_id"], user=admin)

    assert sent["status"] == "sent"
    assert sent["remote_task_id"] == "magic-uuid-1"
    assert (sent["ship_no"], sent["segment_name"]) == ("CMYZ0177", "806C")
    restarted = DispatchRepository(dispatches.database)
    restarted.initialize()
    saved = restarted.get(draft["dispatch_id"])
    assert (saved["ship_no"], saved["segment_name"]) == ("CMYZ0177", "806C")
    assert client.uploads[0]["task_name"] == f"CMYZ0177_806C_V1.0_{client.uploads[0]['file_path'].name}"
    assert sent["uploaded_file_name"] == saved["uploaded_file_name"] == client.uploads[0]["task_name"]
    assert client.uploads[0]["task_name"].endswith(".GEN")
    assert client.assignments == [{
        "task_identifier": draft["task_identifier"],
        "machine_ip": "10.1.133.197",
    }]
    stored = dispatches.get(draft["dispatch_id"])
    assert stored["stage"] == "complete" and stored["attempt_count"] == 1


def test_push_can_start_from_selected_download_without_file_search(state_database, tmp_path: Path):
    client = RecordingMagicClient()
    service, _dispatches, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.get_file("F1A0796D-7118-4E37-8F69-B6D917BD6456")
    downloaded = service.downloads.download(
        document_id=raw["document_id"],
        version_id=raw["version_id"],
        file_path=raw["file_path"],
        user=admin,
    )

    draft = service.create_dispatch(
        document_id=None,
        download_id=downloaded["download_id"],
        machine_ip="10.1.133.197",
        material="AH36",
        thickness=10,
        quantity=1,
        user=admin,
    )
    sent = service.execute_dispatch(draft["dispatch_id"], user=admin)

    assert draft["status"] == "downloaded"
    assert sent["status"] == "sent"
    assert client.uploads[0]["task_name"] == f"CMYZ0177_806C_V1.0_{downloaded['filename']}"
    assert sent["local_file_cleanup"] == {
        "deleted": True,
        "already_deleted": False,
        "error": None,
    }
    stored_download = service.downloads.repository.get(downloaded["download_id"])
    assert stored_download["cleanup_reason"] == "pushed"
    assert stored_download["cleanup_dispatch_id"] == draft["dispatch_id"]
    assert service.downloads.public(stored_download)["available"] is False
    with pytest.raises(DownloadError, match="推送成功后删除"):
        service.downloads.local_file(downloaded["download_id"])


def test_batch_creation_isolates_files_and_reports_duplicates(state_database, tmp_path: Path):
    client = RecordingMagicClient()
    service, _dispatches, admin = _push_service(state_database, tmp_path, client)
    downloaded = []
    for raw in service.pdm.files[:2]:
        downloaded.append(
            service.downloads.download(
                document_id=raw["document_id"],
                version_id=raw["version_id"],
                file_path=raw["file_path"],
                user=admin,
            )
        )

    payload = [
        {
            "download_id": item["download_id"],
            "material": "AH36",
            "thickness": 10,
            "quantity": index,
            "name_check_confirmed": True,
        }
        for index, item in enumerate(downloaded, start=1)
    ]
    created = service.create_dispatch_batch(
        machine_ip="10.1.133.197", items=payload, user=admin
    )

    assert created["created_count"] == 2
    assert created["duplicate_count"] == created["failed_count"] == 0
    assert [item["status"] for item in created["items"]] == ["created", "created"]
    assert [item["dispatch"]["quantity"] for item in created["items"]] == [1, 2]

    repeated = service.create_dispatch_batch(
        machine_ip="10.1.133.197", items=payload, user=admin
    )

    assert repeated["created_count"] == 0
    assert repeated["duplicate_count"] == 2
    assert repeated["failed_count"] == 0
    assert all(item["dispatch"]["dispatch_id"] for item in repeated["items"])


def test_batch_can_create_and_execute_directly_from_pdm_files(state_database, tmp_path: Path):
    client = RecordingMagicClient()
    service, _dispatches, admin = _push_service(state_database, tmp_path, client)
    payload = [
        {
            "document_id": raw["document_id"],
            "version_id": raw["version_id"],
            "file_path": raw["file_path"],
            "material": "AH36",
            "thickness": 10,
            "quantity": index,
            "name_check_confirmed": True,
        }
        for index, raw in enumerate(service.pdm.files[:2], start=1)
    ]

    created = service.create_dispatch_batch(
        machine_ip="10.1.133.197", items=payload, user=admin
    )
    sent = [
        service.execute_dispatch(item["dispatch"]["dispatch_id"], user=admin)
        for item in created["items"]
    ]

    assert created["created_count"] == 2
    assert [item["document_id"] for item in created["items"]] == [
        item["document_id"] for item in payload
    ]
    assert all(item["download_id"] is None for item in created["items"])
    assert [item["status"] for item in sent] == ["sent", "sent"]
    assert len(client.uploads) == len(client.assignments) == 2


def test_direct_batch_rechecks_selected_pdm_version_and_path(state_database, tmp_path: Path):
    client = RecordingMagicClient()
    service, _dispatches, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.files[0]
    common = {
        "document_id": raw["document_id"],
        "version_id": raw["version_id"],
        "file_path": raw["file_path"],
        "material": "AH36",
        "thickness": 10,
        "quantity": 1,
    }

    for changed in (
        {**common, "version_id": "stale-version"},
        {**common, "file_path": "another/file.GEN"},
    ):
        result = service.create_dispatch_batch(
            machine_ip="10.1.133.197", items=[changed], user=admin
        )
        assert result["failed_count"] == 1
        assert "已变化" in result["items"][0]["error"]


@pytest.mark.parametrize("sequence", range(1, 6))
def test_z_prefix_still_provides_parameters_and_segment(state_database, tmp_path: Path, sequence: int) -> None:
    filename = f"Z806C080A0{sequence:02d}.gen"
    assert standard_instruction_parameters(filename) == ("A0", 8.0)
    assert standard_instruction_parameters(filename.lower()) == ("a0", 8.0)
    service, _, admin = _service(state_database, tmp_path)
    raw = service.pdm.files[0]
    raw["document_no"] = filename
    common = {"document_id": raw["document_id"], "version_id": raw["version_id"],
              "file_path": raw["file_path"], "material": "A0", "thickness": 8.0, "quantity": 1}
    accepted = service.create_dispatch_batch(machine_ip="10.1.133.197", items=[common], user=admin)
    assert accepted["created_count"] == 1
    assert accepted["items"][0]["dispatch"]["segment_name"] == "806C"
