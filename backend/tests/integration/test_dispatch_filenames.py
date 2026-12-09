from pathlib import Path

import pytest

from app.modules.dispatch.service import standard_instruction_parameters
from app.modules.dispatch.routes import (
    DispatchBatchCreateRequest,
)
from tests.dispatch_fixtures import RecordingMagicClient
from tests.dispatch_fixtures import push_service as _push_service


def test_task_name_uses_ship_number_not_project_display_name(state_database, tmp_path):
    client = RecordingMagicClient()
    service, _, admin = _push_service(state_database, tmp_path, client)
    service.pdm.projects[0]["ship_no"] = "CMIP-F262004"
    service.pdm.projects[0]["project_name"] = "3800m³LEG罐-1"
    service.pdm.files[0].update(version="2", document_no="Z806C080A001.gen")
    draft = service.create_dispatch(document_id=service.pdm.files[0]["document_id"],
        machine_ip="10.1.133.197", material="A0", thickness=8, quantity=1, user=admin)
    service.execute_dispatch(draft["dispatch_id"], user=admin, segment_name="ignored-for-standard")
    assert client.uploads[0]["task_name"] == "CMIP-F262004_806C_V2_Z806C080A001.gen"
    assert client.uploads[0]["file_path"].name == "Z806C080A001.gen"


@pytest.mark.parametrize("segment, material, thickness, quantity, name_prefix", [
    (None, None, None, None, "CMYZ0177_V1.0"),
    (" 806C ", "X7NI9", 8, 2, "CMYZ0177_806C_V1.0"),
])
def test_tank_batch_dispatches_with_optional_parameters(
    state_database, tmp_path, segment, material, thickness, quantity, name_prefix,
):
    client = RecordingMagicClient()
    service, _, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.files[0]
    raw["document_no"] = "GTBB008X7NI901.gen"
    payload = DispatchBatchCreateRequest(
        machine_ip="10.1.133.197",
        items=[dict(document_id=raw["document_id"], version_id=raw["version_id"], file_path=raw["file_path"],
                    material=material, thickness=thickness, quantity=quantity)],
    )
    result = service.create_dispatch_batch(
        machine_ip=payload.machine_ip, items=[item.model_dump() for item in payload.items], user=admin,
    )
    assert result["created_count"] == 1
    draft = result["items"][0]["dispatch"]
    service.execute_dispatch(draft["dispatch_id"], user=admin, segment_name=segment)
    upload = client.uploads[0]
    assert upload["task_name"] == f"{name_prefix}_GTBB008X7NI901.gen"
    assert (upload["material"], upload["thickness"], upload["count"]) == (material, thickness, quantity or 1)
    assert client.assignments[0]["machine_ip"] == "10.1.133.197"
    saved = service.get_dispatch(draft["dispatch_id"])
    assert (saved["ship_no"], saved["segment_name"], saved["status"]) == (
        "CMYZ0177", segment.strip() if segment else None, "sent",
    )


def test_nc_file_without_ship_number_or_parameters_reaches_the_target_machine(state_database, tmp_path):
    client = RecordingMagicClient()
    service, _, admin = _push_service(state_database, tmp_path, client)
    service.pdm.projects[0]["ship_no"] = ""
    raw = service.pdm.files[0]
    raw.update(document_no="GTBB008X7NI901.NC", file_path="project/GTBB008X7NI901.NC")
    draft = service.create_dispatch(document_id=raw["document_id"], machine_ip="10.1.133.197", user=admin)
    sent = service.execute_dispatch(draft["dispatch_id"], user=admin)
    assert sent["status"] == "sent"
    assert (sent["ship_no"], sent["segment_name"]) == (None, None)
    upload = client.uploads[0]
    assert upload["task_name"] == "V1.0_GTBB008X7NI901.NC"
    assert upload["file_path"].name == "GTBB008X7NI901.NC"
    assert (upload["material"], upload["thickness"], upload["count"]) == (None, None, 1)
    assert client.assignments == [
        {"task_identifier": upload["task_identifier"], "machine_ip": "10.1.133.197"},
    ]


def test_long_upload_name_keeps_suffix_and_ignores_oversize_legacy_segment(state_database, tmp_path):
    client = RecordingMagicClient()
    service, repository, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.files[0]
    segment = "A" * 81
    raw.update(document_no=f"Z{segment}080A001_{'板件' * 80}.GEN", file_path="files/physical.bin")
    service.pdm.projects[0]["ship_no"] = "项目船号" * 30
    draft = service.create_dispatch(document_id=raw["document_id"], machine_ip="10.1.133.197", user=admin)
    with repository.connect() as connection:
        connection.execute("UPDATE cutting_dispatches SET segment_name=%s WHERE dispatch_id=%s",
                           (segment, draft["dispatch_id"]))
    sent = service.execute_dispatch(draft["dispatch_id"], user=admin)
    assert sent["status"] == "sent"
    assert sent["segment_name"] is None
    assert repository.get(draft["dispatch_id"])["segment_name"] is None
    upload = client.uploads[0]
    assert upload["file_path"].suffix == ".GEN"
    assert upload["task_name"].endswith(".GEN")
    assert len(upload["task_name"].encode("utf-8")) <= 255


@pytest.mark.parametrize('code', ['A0', 'A2', 'A6', 'SS', 'B0', 'A7', 'X9', '7X', '00', 'q7', '@0', '中钢', '🧪0'])
def test_material_code_is_stored_checked_and_uploaded_verbatim(state_database, tmp_path: Path, code: str) -> None:
    filename = f'S803C320{code}01L.gen'
    assert standard_instruction_parameters(filename) == (code, 32.0)
    client = RecordingMagicClient()
    service, _dispatches, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.files[0]
    raw['document_no'] = filename
    item = {'document_id': raw['document_id'], 'version_id': raw['version_id'],
            'file_path': raw['file_path'], 'material': code, 'thickness': 32, 'quantity': 1}
    created = service.create_dispatch_batch(machine_ip='10.1.133.197', items=[item], user=admin)
    assert created['created_count'] == 1, created
    dispatch = created['items'][0]['dispatch']
    assert dispatch['material'] == code
    result = service.execute_dispatch(dispatch['dispatch_id'], user=admin)
    assert result['status'] == 'sent'
    assert client.uploads[0]['material'] == code


def test_dispatch_uses_explicit_parameters_when_the_filename_suggests_different_values(state_database, tmp_path: Path) -> None:
    client = RecordingMagicClient()
    service, _, admin = _push_service(state_database, tmp_path, client)
    raw = service.pdm.files[0]
    raw["document_no"] = "P123C120A601.GEN"
    common = {
        "document_id": raw["document_id"],
        "version_id": raw["version_id"],
        "file_path": raw["file_path"],
        "material": "B0",
        "thickness": 10.0,
        "quantity": 1,
    }
    result = service.create_dispatch_batch(machine_ip="10.1.133.197", items=[common], user=admin)
    assert result["created_count"] == 1
    service.execute_dispatch(result["items"][0]["dispatch"]["dispatch_id"], user=admin)
    assert (client.uploads[0]["material"], client.uploads[0]["thickness"]) == ("B0", 10.0)
