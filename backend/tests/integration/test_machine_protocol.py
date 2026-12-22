import hashlib
from pathlib import Path

import httpx
import pytest

from app.modules.dispatch.magic_box import (
    MagicBoxClient,
    MagicBoxConfig,
    MagicBoxError,
)


@pytest.mark.parametrize("material, thickness", [("AH36", 12), (None, None)])
def test_upload_uses_composite_name_for_task_and_file_with_signed_headers(
    tmp_path: Path, material, thickness
):
    requests = []

    def handler(request: httpx.Request):
        requests.append(request)
        if request.url.path == "/api/task/upload":
            return httpx.Response(200, json={"status": 0, "data": "remote-uuid"})
        if request.url.path == "/api/task/assign":
            return httpx.Response(200, json={"status": 0, "data": None})
        raise AssertionError(request.url.path)

    path = tmp_path / "PANEL-001.GEN"
    path.write_bytes(b"GEN-CONTENT")
    client = MagicBoxClient(
        MagicBoxConfig("http://magic.invalid:8080", "token", "secret", ("192.0.2.10",)),
        transport=httpx.MockTransport(handler),
        clock_ms=lambda: 1000,
    )

    assert (
        client.upload_task(
            task_identifier="dsp_unique",
            task_name="CMIP-F262004_806C_V2_PANEL-001.GEN",
            file_path=path,
            file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            material=material,
            thickness=thickness,
            count=1,
        )
        == "remote-uuid"
    )
    client.assign_task(task_identifier="dsp_unique", machine_ip="192.0.2.10")

    upload = requests[0]
    body = upload.content
    assert b'name="taskName"\r\n\r\nCMIP-F262004_806C_V2_PANEL-001.GEN' in body
    assert b'name="taskFile"; filename="CMIP-F262004_806C_V2_PANEL-001.GEN"' in body
    assert b"GEN-CONTENT" in body
    assert f'name="material"\r\n\r\n{material or ""}\r\n'.encode() in body
    assert f'name="thickness"\r\n\r\n{thickness or 0}\r\n'.encode() in body
    assert b'name="count"\r\n\r\n1\r\n' in body
    assert b'name="taskIdentifier"' in body and b"dsp_unique" in body
    assert upload.headers["timestamp"] == "1000"
    expected = hashlib.md5(b"timestamp=1000&token=token&secret=secret", usedforsecurity=False).hexdigest()
    assert upload.headers["sign"] == expected
    assert requests[1].headers["timestamp"] == "1001"
    assert requests[1].headers.get("secret") is None


@pytest.mark.parametrize("operation", ["upload", "assign", "cancel"])
def test_explicit_business_rejection_is_safe_but_transport_failure_is_unknown(tmp_path, operation):
    path = tmp_path / "cut.GEN"
    path.write_bytes(b"cut")
    for status, unknown in [(200, False), (500, True)]:
        client = MagicBoxClient(
            MagicBoxConfig("http://magic.invalid", "t", "s"),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(status, json={"status": 1001, "msg": "rejected"})
            ),
        )
        with pytest.raises(MagicBoxError) as error:
            if operation == "upload":
                client.upload_task(
                    task_identifier="id",
                    task_name=path.name,
                    file_path=path,
                    file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    material=None,
                    thickness=None,
                    count=1,
                )
            elif operation == "assign":
                client.assign_task(task_identifier="id", machine_ip="10.1.1.1")
            else:
                client.cancel_assignment(task_identifier="id")
        assert error.value.outcome_unknown is unknown


def test_unreadable_file_before_request_is_safe(tmp_path):
    client = MagicBoxClient(
        MagicBoxConfig("http://magic.invalid", "t", "s"),
        transport=httpx.MockTransport(lambda _: pytest.fail("must not send")),
    )
    with pytest.raises(MagicBoxError) as error:
        client.upload_task(
            task_identifier="id",
            task_name="missing.GEN",
            file_path=tmp_path / "missing.GEN",
            file_sha256="0" * 64,
            material=None,
            thickness=None,
            count=1,
        )
    assert error.value.outcome_unknown is False
