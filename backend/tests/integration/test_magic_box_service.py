import hashlib
from pathlib import Path

import httpx
import pytest

from app.modules.dispatch.magic_box_repository import MagicBoxConfigRepository
from app.modules.dispatch.magic_box import (
    MagicBoxClient,
    MagicBoxConfig,
    MagicBoxConfigProvider, import_magic_box,
    MagicBoxError,
)
from app.core.report_deadline import operation_deadline
from app.core.report_deadline import ReportOperationTimeout
from app.core.request_cancellation import SqlRequestCancelled
from app.core.sql_capacity import SqlCapacityError


class ConfigRows:
    def __init__(self, cutter03_ip: str | None) -> None:
        self.cutter03_ip = cutter03_ip

    def fetch_all(self, sql, parameters):
        assert "dbo.SYS_CONFIG" in sql
        assert sql.count("?") == len(parameters)
        assert tuple(parameters) == (
            "CUTTER_GATEWAY", "CUTTER_TOKEN", "CUTTER_SECRET",
            "CUTTER01_IP", "CUTTER02_IP", "CUTTER03_IP",
        )
        rows = [
            {"CONFIG_NAME": "CUTTER_GATEWAY", "CONFIG_VALUE": "http://10.147.1.41:8080"},
            {"CONFIG_NAME": "CUTTER_TOKEN", "CONFIG_VALUE": "token-value"},
            {"CONFIG_NAME": "CUTTER_SECRET", "CONFIG_VALUE": "secret-value"},
            {"CONFIG_NAME": "CUTTER01_IP", "CONFIG_VALUE": "10.147.1.40"},
            {"CONFIG_NAME": "CUTTER02_IP", "CONFIG_VALUE": "10.147.1.38"},
        ]
        if self.cutter03_ip is not None:
            rows.insert(0, {"CONFIG_NAME": "CUTTER03_IP", "CONFIG_VALUE": self.cutter03_ip})
        return rows


@pytest.mark.parametrize("cutter03_ip, expected", [
    (None, ("10.147.1.40", "10.147.1.38")),
    ("10.147.1.85", ("10.147.1.40", "10.147.1.38", "10.147.1.85")),
    ("10.147.1.38", ("10.147.1.40", "10.147.1.38")),
])
def test_config_provider_reads_whitelist_and_hides_secrets(cutter03_ip: str | None, expected: tuple[str, ...]) -> None:
    provider = MagicBoxConfigProvider(import_magic_box(MagicBoxConfigRepository(ConfigRows(cutter03_ip))))

    config = provider.get()
    public = provider.public_status()

    assert config.machine_ips == expected
    assert public["machine_ips"] == list(expected)
    assert public["configured"] is True
    assert "token-value" not in repr(public)
    assert "secret-value" not in repr(public)


@pytest.mark.parametrize('error', [SqlRequestCancelled('cancelled'), SqlCapacityError('queue_full'), ReportOperationTimeout('deadline')])
def test_config_read_preserves_cancellation_and_resource_errors(error):
    class Unavailable:
        def fetch_all(self, *args): raise error
    with pytest.raises(type(error)) as caught:
        import_magic_box(MagicBoxConfigRepository(Unavailable()))
    assert caught.value is error


@pytest.mark.parametrize("material, thickness", [("AH36", 12), (None, None)])
def test_upload_uses_composite_name_for_task_and_file_with_signed_headers(tmp_path: Path, material, thickness):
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
        MagicBoxConfig("http://magic.internal:8080", "token", "secret", ("10.1.1.2",)),
        transport=httpx.MockTransport(handler),
        clock_ms=lambda: 1000,
    )

    assert client.upload_task(
        task_identifier="dsp_unique",
        task_name="CMIP-F262004_806C_V2_PANEL-001.GEN",
        file_path=path,
        material=material,
        thickness=thickness,
        count=1,
    ) == "remote-uuid"
    client.assign_task(task_identifier="dsp_unique", machine_ip="10.1.1.2")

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
    expected = hashlib.md5(
        b"timestamp=1000&token=token&secret=secret", usedforsecurity=False
    ).hexdigest()
    assert upload.headers["sign"] == expected
    assert requests[1].headers["timestamp"] == "1001"
    assert requests[1].headers.get("secret") is None


@pytest.mark.parametrize("fault", ["timeout", "disconnect", "non_json", "array",
    "server_error", "missing_status", "boolean_status", "missing_uuid", "object_uuid"])
def test_uncertain_upload_never_becomes_a_safe_retry(tmp_path, fault):
    def handler(request):
        if fault == "timeout":
            raise httpx.ReadTimeout("lost response", request=request)
        if fault == "disconnect":
            raise httpx.ReadError("connection lost", request=request)
        if fault == "non_json":
            return httpx.Response(200, text="proxy response")
        if fault == "array":
            return httpx.Response(200, json=[])
        if fault == "server_error":
            return httpx.Response(503, json={"status": 1})
        if fault == "missing_status":
            return httpx.Response(200, json={"data": "uuid"})
        if fault == "boolean_status":
            return httpx.Response(200, json={"status": False, "data": "uuid"})
        return httpx.Response(200, json={"status": 0,
            "data": {} if fault == "object_uuid" else None})

    path = tmp_path / "cut.GEN"
    path.write_bytes(b"cut")
    client = MagicBoxClient(MagicBoxConfig("http://magic.internal", "t", "s"),
        transport=httpx.MockTransport(handler))
    with pytest.raises(MagicBoxError) as error:
        client.upload_task(task_identifier="same-id", task_name=path.name,
            file_path=path, material=None, thickness=None, count=1)
    assert error.value.outcome_unknown is True


@pytest.mark.parametrize("operation", ["upload", "assign", "cancel"])
def test_explicit_business_rejection_is_safe_but_transport_failure_is_unknown(tmp_path, operation):
    path = tmp_path / "cut.GEN"
    path.write_bytes(b"cut")
    for status, unknown in [(200, False), (500, True)]:
        client = MagicBoxClient(MagicBoxConfig("http://magic.internal", "t", "s"),
            transport=httpx.MockTransport(lambda _: httpx.Response(status,
                json={"status": 1001, "msg": "rejected"})))
        with pytest.raises(MagicBoxError) as error:
            if operation == "upload":
                client.upload_task(task_identifier="id", task_name=path.name,
                    file_path=path, material=None, thickness=None, count=1)
            elif operation == "assign":
                client.assign_task(task_identifier="id", machine_ip="10.1.1.1")
            else:
                client.cancel_assignment(task_identifier="id")
        assert error.value.outcome_unknown is unknown


def test_unreadable_file_before_request_is_safe(tmp_path):
    client = MagicBoxClient(MagicBoxConfig("http://magic.internal", "t", "s"),
        transport=httpx.MockTransport(lambda _: pytest.fail("must not send")))
    with pytest.raises(MagicBoxError) as error:
        client.upload_task(task_identifier="id", task_name="missing.GEN",
            file_path=tmp_path / "missing.GEN", material=None, thickness=None, count=1)
    assert error.value.outcome_unknown is False


def test_request_timeout_is_capped_by_shared_operation_deadline(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def request(self, method, path, **kwargs):
            return httpx.Response(200, json={"status": 0, "data": []})

    monkeypatch.setattr("app.modules.dispatch.magic_box.httpx.Client", FakeClient)
    client = MagicBoxClient(
        MagicBoxConfig("http://magic.internal", "token", "secret"), timeout=60
    )

    with operation_deadline(5):
        assert client.list_machines() == []

    assert 0 < captured["timeout"] <= 5


def test_operation_deadline_is_reported_as_magic_box_timeout():
    client = MagicBoxClient(
        MagicBoxConfig("http://magic.internal", "token", "secret"), timeout=60
    )

    with operation_deadline(0), pytest.raises(MagicBoxError) as error:
        client.list_machines()

    assert error.value.status_code == 504
    assert error.value.outcome_unknown is False
