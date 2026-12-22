from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.auth import _envelope, _now, _verify_current_admin_password, local_member_login_ids, require_admin
from app.api.route_policy import scoped_route
from app.api.runtime import application_state, request_settings, runtime_state
from app.api.workloads import authentication_requests
from app.models.contracts import ApiEnvelope, Page
from app.models.sso import AuthUser
from app.modules.auth.access import (
    PERMISSIONS, AccessAudit, AccessCatalog, AccessRole, Assignment, ChangeRole, DeletedRole, RemoveRole, SaveRole,
)
from app.modules.auth.authorization import assign_role
from app.modules.auth.repository import AccessConflict, AccessRepository
from app.modules.auth.worker import WorkerAuthenticationUnavailableError

router = APIRouter(prefix="/api/v1/auth/access", tags=["access"], dependencies=[Depends(require_admin)],
                   route_class=scoped_route("none"))


@contextmanager
def _change(request: Request) -> Iterator[str]:
    try:
        yield _now(request_settings(request)).isoformat(timespec="microseconds")
    except AccessConflict as exc:
        raise HTTPException(409, str(exc)) from exc


def _repository(request: Request) -> AccessRepository:
    return AccessRepository(application_state(request).database)


@router.get("/roles", response_model=ApiEnvelope[AccessCatalog])
def access_roles(request: Request) -> dict:
    return _envelope(request, {"roles": _repository(request).roles(), "permissions": list(PERMISSIONS.values())})


@authentication_requests.route(router.post("/roles", status_code=201, response_model=ApiEnvelope[AccessRole]))
def create_role(request: Request, payload: SaveRole, admin: dict = Depends(require_admin)) -> dict:
    with _change(request) as now:
        return _envelope(request, _repository(request).save(
            actor=admin, now=now, name=payload.name, permissions=payload.permissions))


@authentication_requests.route(router.put("/roles/{role_id}", response_model=ApiEnvelope[AccessRole]))
def update_role(request: Request, role_id: str, payload: ChangeRole, admin: dict = Depends(require_admin)) -> dict:
    with _change(request) as now:
        return _envelope(request, _repository(request).save(
            actor=admin, now=now, name=payload.name, permissions=payload.permissions,
            role_id=role_id, revision=payload.revision))


@authentication_requests.route(router.delete("/roles/{role_id}", response_model=ApiEnvelope[DeletedRole]))
def delete_role(request: Request, role_id: str, payload: RemoveRole, admin: dict = Depends(require_admin)) -> dict:
    with _change(request) as now:
        _repository(request).delete(role_id, payload.revision, actor=admin, now=now)
    return _envelope(request, {"deleted": True})


@authentication_requests.route(router.put("/assignment", response_model=ApiEnvelope[AuthUser]))
def set_assignment(request: Request, payload: Assignment, admin: dict = Depends(require_admin)) -> dict:
    if payload.current_password is not None:
        _verify_current_admin_password(request, admin, payload.current_password)
    with _change(request) as now:
        identity = None
        if payload.external_id:
            try:
                identity = runtime_state(request).worker_auth.find_person(payload.external_id)
            except WorkerAuthenticationUnavailableError as exc:
                raise HTTPException(503, "HR 人员数据库暂时不可用") from exc
            if identity is None:
                raise HTTPException(404, "HR 人员不存在或账号不可用")
        result = assign_role(application_state(request).database, payload, actor=admin, now=now,
                             identity=identity, local_login_ids=local_member_login_ids(request))
    return _envelope(request, result)


@router.get("/audits", response_model=ApiEnvelope[Page[AccessAudit]])
def access_audits(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)) -> dict:
    return _envelope(request, _repository(request).audits(page, page_size))
