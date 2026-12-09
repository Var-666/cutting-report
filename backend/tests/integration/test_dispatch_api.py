from pathlib import Path

import pytest

from app.modules.dispatch.service import (
    DispatchNotFoundError,
)
from app.modules.dispatch.routes import (
    DispatchCreateRequest,
    DispatchExecuteRequest,
)
from app.modules.dispatch.routes import (
    create_dispatch as create_dispatch_api,
)
from app.modules.dispatch.routes import (
    execute_dispatch as execute_dispatch_api,
)
from app.modules.dispatch.routes import (
    get_dispatch as get_dispatch_api,
)
from tests.dispatch_fixtures import RecordingMagicClient
from tests.dispatch_fixtures import dispatch_service as _service
from tests.dispatch_fixtures import push_service as _push_service
from tests.web_fixtures import embedded_app, replace_database_services, request_for


def test_single_dispatch_api_accepts_omitted_parameters_and_exposes_current_status(state_database, tmp_path: Path) -> None:
    service, _dispatches, admin = _service(state_database, tmp_path)
    raw = service.pdm.files[0]
    app = embedded_app(service.settings)
    replace_database_services(app, cutting_dispatch=service)
    request = request_for(app, request_id="dispatch-test")
    payload = DispatchCreateRequest(
        document_id=raw["document_id"],
        machine_ip="10.1.133.197",
    )
    created = create_dispatch_api(payload, request, admin)["data"]
    current = get_dispatch_api(created["dispatch_id"], request)["data"]
    assert current["dispatch_id"] == created["dispatch_id"]
    assert current["status"] == "waiting_source"
    assert (current["material"], current["thickness"], current["quantity"]) == (None, None, 1)
    with pytest.raises(DispatchNotFoundError):
        service.get_dispatch("missing-dispatch")


def test_execute_api_forwards_manual_segment_and_keeps_body_optional(state_database, tmp_path):
    service, dispatches, user = _push_service(state_database, tmp_path, RecordingMagicClient())
    app = embedded_app(service.settings)
    replace_database_services(app, cutting_dispatch=service)
    request = request_for(app, request_id="segment-test")
    drafts = []
    for index, file in enumerate(service.pdm.files):
        file["document_no"] = f"unnamed-part-{index}.NC"
        draft = service.create_dispatch(document_id=file["document_id"], machine_ip="10.1.133.197",
                                        material=None, thickness=None, quantity=1, user=user)
        drafts.append(draft["dispatch_id"])
    execute_dispatch_api(drafts[0], request, DispatchExecuteRequest(segment_name=" 806C "), user=user)
    execute_dispatch_api(drafts[1], request, user=user)
    execute_dispatch_api(drafts[2], request, DispatchExecuteRequest(segment_name="  "), user=user)
    assert [dispatches.get(identifier)["segment_name"] for identifier in drafts] == ["806C", None, None]
