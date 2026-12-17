from tests.energy_fixtures import GAS, START, END, configured, readings
from datetime import timedelta
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
import pytest
from app.modules.energy.client import EnergyApiClient, EnergyApiError, EnergyAuthenticationError
from app.core.report_deadline import report_deadline


from tests.task_energy_fixtures import OpenerStub
from tests.task_energy_fixtures import login


def test_energy_request_uses_remaining_report_deadline():
    opener = OpenerStub(login())
    client = EnergyApiClient(configured(), opener=opener)
    with report_deadline(1):
        client._request("api/test")
    assert 0 < opener.timeouts[0] <= 1


def test_client_login_contract_encoding_and_cache(caplog):
    opener = OpenerStub(login(), readings(), readings())
    client = EnergyApiClient(configured(), opener=opener)
    first = client.fetch((GAS,), START, END)
    first.clear()
    assert client.fetch((GAS,), START, END)
    client.fetch((GAS,), START, END, force=True)
    assert len(opener.requests) == 3
    request = opener.requests[0]
    assert request.get_method() == "GET"
    assert parse_qs(urlsplit(request.full_url).query)["pwd"] == ["test &+# password"]
    post = opener.requests[1]
    assert post.get_method() == "POST"
    assert post.get_header("Authorization") == "BasicAuth private-test-token"
    assert post.get_header("Iszipen") == "0"
    assert json.loads(post.data) == {"CompanyId": "company-test", "Ids": [GAS],
        "Stime": "2026-08-18 08:00:00", "Etime": "2026-08-18 08:02:00"}
    assert all("SaveCollectValue" not in request.full_url for request in opener.requests)
    assert "private-test-token" not in caplog.text
    assert "test &+# password" not in repr(configured())


@pytest.mark.parametrize("payload", [json.dumps(readings()), {"IsSuccess": True, "Content": json.dumps(readings())}])
def test_client_unwraps_json_string(payload):
    client = EnergyApiClient(configured(), opener=OpenerStub(login(), payload))
    assert client.fetch((GAS,), START, END) == readings()


def test_auth_expiry_relogs_once():
    opener = OpenerStub(login("expired"), {"IsSuccess": False, "Content": "401"}, login("new"), readings())
    client = EnergyApiClient(configured(), opener=opener)
    assert client.fetch((GAS,), START, END)
    assert len(opener.requests) == 4
    assert opener.requests[-1].get_header("Authorization") == "BasicAuth new"


def test_repeated_auth_failure_is_bounded():
    error = {"IsSuccess": False, "Content": "401", "Remark": "password=secret"}
    opener = OpenerStub(login(), error, login(), error)
    with pytest.raises(EnergyAuthenticationError, match="认证失败") as exc:
        EnergyApiClient(configured(), opener=opener).fetch((GAS,), START, END)
    assert len(opener.requests) == 4
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize("bad", [URLError("http://host/?pwd=secret"), b"not-json", {"IsSuccess": False, "Content": "500", "Remark": "secret"}, {"unexpected": []}])
def test_client_failure_sanitized_and_not_cached_as_empty(bad):
    opener = OpenerStub(login(), bad, readings())
    client = EnergyApiClient(configured(), opener=opener)
    with pytest.raises(EnergyApiError) as exc:
        client.fetch((GAS,), START, END)
    assert "secret" not in str(exc.value)
    with pytest.raises(EnergyApiError):
        client.fetch((GAS,), START, END)
    assert len(opener.requests) == 2
    assert client.fetch((GAS,), START, END, force=True)


def test_long_query_chunks_and_does_not_leak_partial_result():
    opener = OpenerStub(login(), readings(), URLError("offline"))
    client = EnergyApiClient(configured(), opener=opener)
    with pytest.raises(EnergyApiError):
        client.fetch((GAS,), START, START + timedelta(days=2))
    bodies = [json.loads(req.data) for req in opener.requests if req.data]
    assert bodies[0]["Etime"] == bodies[1]["Stime"]


def test_historical_month_fetch_uses_week_chunks():
    opener = OpenerStub(login(), readings(), readings())
    client = EnergyApiClient(configured(), opener=opener)

    rows, fresh = client.fetch_observed((GAS,), START, START + timedelta(days=8), monthly=True)
    assert fresh and rows == readings() + readings()

    bodies = [json.loads(req.data) for req in opener.requests if req.data]
    assert len(bodies) == 2
    assert bodies[0]["Etime"] == (START + timedelta(days=7)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    assert bodies[0]["Etime"] == bodies[1]["Stime"]
