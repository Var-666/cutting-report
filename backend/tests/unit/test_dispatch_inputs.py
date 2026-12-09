
import pytest
from pydantic import ValidationError

from app.modules.dispatch.service import (
    magic_box_upload_name,
    standard_instruction_parameters,
    standard_instruction_segment,
)
from app.modules.dispatch.routes import (
    DispatchBatchCreateRequest,
    DispatchExecuteRequest,
)
from app.services.file_source import normalize_relative_path


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "",
        "../secret.GEN",
        "CMYZ0177/../../secret.GEN",
        "/etc/passwd",
        r"D:\File\secret.GEN",
        "folder/\x00secret.GEN",
    ],
)
def test_relative_path_normalization_rejects_unsafe_paths(unsafe_path: str) -> None:
    with pytest.raises(ValueError):
        normalize_relative_path(unsafe_path)


def test_relative_path_normalization_accepts_database_path() -> None:
    assert (
        normalize_relative_path(
            r"CMYZ0177\PK-707C1\f7e50f62-d508-430e-8309-8bf309568095.GEN"
        )
        == "CMYZ0177/PK-707C1/f7e50f62-d508-430e-8309-8bf309568095.GEN"
    )


def test_standard_name_parser_matches_browser_rules() -> None:
    assert standard_instruction_parameters(r"folder\P123C120A601.GEN") == ("A6", 12.0)
    assert standard_instruction_parameters("s001c080ss99.txt") == ("ss", 8.0)
    assert standard_instruction_parameters("custom.GEN") is None
    assert standard_instruction_parameters("P123C000A601.GEN") is None


@pytest.mark.parametrize("filename", [
    "P403P080A601", "P403P080A601B.gen", "P403P080A6",
    "P403P080A600.gen", "P12X080A601AB.txt", r"folder\P403P080A601C.GEN",
    "P403P080A601B135A001.gen",
])
def test_name_parameters_ignore_product_code_and_trailing_suffix(filename: str) -> None:
    assert standard_instruction_parameters(filename) == ("A6", 8.0)


@pytest.mark.parametrize("filename", [
    "prefix-P403P080A601.gen", "P403P000A601.gen", "P403P08A601.gen",
    "P403P080.gen", "P403P080A.gen", "P403P080A601.pdf",
    "Z806C000A001.gen", "Z806C080B.gen", "Z806C080A001.pdf", "X806C080A001.gen",
])
def test_unreadable_name_parameters_still_require_manual_input(filename: str) -> None:
    assert standard_instruction_parameters(filename) is None


def test_batch_request_limits_files_and_validates_file_references():
    valid_item = {
        "download_id": f"dl_{'a' * 32}",
        "material": "AH36",
        "thickness": 10,
        "quantity": 1,
    }
    payload = DispatchBatchCreateRequest(
        machine_ip="10.1.133.197",
        items=[
            {**valid_item, "download_id": f"dl_{index:032x}"}
            for index in range(100)
        ],
    )
    assert len(payload.items) == 100

    with pytest.raises(ValidationError) as too_many:
        DispatchBatchCreateRequest(
            machine_ip="10.1.133.197",
            items=[
                {**valid_item, "download_id": f"dl_{index:032x}"}
                for index in range(101)
            ],
        )
    assert too_many.value.errors()[0]["loc"] == ("items",)
    assert too_many.value.errors()[0]["type"] == "too_long"
    with pytest.raises(ValidationError):
        DispatchBatchCreateRequest(
            machine_ip="10.1.133.197",
            items=[{**valid_item, "material": "", "thickness": 0}],
        )

    direct_item = {
        "document_id": "pdm-document-1",
        "version_id": "version-1",
        "file_path": "project/file.GEN",
        "material": "AH36",
        "thickness": 10,
        "quantity": 1,
    }
    assert DispatchBatchCreateRequest(
        machine_ip="10.1.133.197", items=[direct_item]
    ).items[0].document_id == "pdm-document-1"
    for invalid in (
        {**direct_item, "file_path": None},
        {**direct_item, "download_id": f"dl_{'b' * 32}"},
        {key: value for key, value in direct_item.items() if key != "document_id"},
    ):
        with pytest.raises(ValidationError):
            DispatchBatchCreateRequest(
                machine_ip="10.1.133.197", items=[invalid]
            )


@pytest.mark.parametrize("filename,expected", [
    ("Z806C080A001.gen", "806C"), (r"folder\s306c095A602L.GEN", "306C"),
    ("P403P080A601B.gen", "403P"), ("custom.GEN", None),
    ("Z806C000A001.gen", None), ("Z806C080A001.pdf", None),
    ("Z" + "A" * 81 + "080A001.gen", None),
])
def test_task_segment_uses_the_existing_instruction_name_rules(filename, expected):
    assert standard_instruction_segment(filename) == expected


@pytest.mark.parametrize("version", ["V", "v"])
def test_tank_upload_keeps_single_v_version(version):
    assert magic_box_upload_name("CMGT0063", None, version, "GTTT018X7NI903.gen") == (
        "CMGT0063_V_GTTT018X7NI903.gen"
    )


@pytest.mark.parametrize("value", ["806C\n", "806\x00C", "x" * 81])
def test_execute_request_rejects_invalid_manual_segments(value):
    with pytest.raises(ValidationError):
        DispatchExecuteRequest(segment_name=value)
