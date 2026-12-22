from __future__ import annotations

import secrets
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, SecretStr, field_validator
from app.api.route_policy import scoped_route
from app.api.permissions import authorize_member
from app.runtime.web import run_request_sync as run_in_threadpool
from starlette.responses import RedirectResponse

from app.core.operations_logging import event
from app.api.workloads import authentication_requests
from app.api.runtime import application_state, request_settings, runtime_state
from app.config import Settings
from app.core.request_cancellation import (
    cancellation_owner, current_request_id, sql_request_cancellations,
)
from app.database.identity_security import AuthenticationError
from app.modules.auth.authorization import grant_external_admin, revoke_external_admin
from app.modules.auth.worker import WorkerAuthenticationUnavailableError
from app.modules.auth.sso import SsoError
from app.models.contracts import ApiEnvelope
from app.models.sso import AuthStatus


logger = logging.getLogger(__name__)

SESSION_COOKIE = "cutting_session"
SESSION_EXPIRED_HEADER = {"X-Session-Expired": "1"}
router = APIRouter(
    prefix="/api/v1/auth", tags=["authentication"],
    route_class=scoped_route('none'),
)
status_router = APIRouter(tags=['authentication'])
SSO_BROWSER_COOKIE = 'cutting_sso_browser'


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("账号不能为空")
        return cleaned


class LocalAccountRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=128)


class WorkerLoginRequest(BaseModel):
    group_no: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("group_no")
    @classmethod
    def strip_group_no(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("集团工号不能为空")
        return cleaned


class UserCreateRequest(LocalAccountRequest):
    display_name: str = Field(min_length=1, max_length=64)
    role: str = Field(default="worker", pattern=r"^(admin|worker)$")

    @field_validator("username", "display_name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空")
        return cleaned


class BootstrapRequest(LocalAccountRequest):
    display_name: str = Field(min_length=1, max_length=64)


class AdminGrantRequest(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    current_password: SecretStr = Field(min_length=1, max_length=128)


class AdminRevokeRequest(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)


def _now(settings: Settings) -> datetime:
    return datetime.now(ZoneInfo(settings.timezone))


def _envelope(request: Request, data: object) -> dict:
    return {
        "success": True,
        "data": data,
        "request_id": request.state.request_id,
    }


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.auth_session_hours * 3600,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="lax",
        path="/",
    )


def _users(request: Request):
    return application_state(request).users


def _sessions(request: Request):
    return application_state(request).sessions


async def optional_user(
    request: Request,
    session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> dict | None:
    settings = await run_in_threadpool(request_settings, request)
    user = await run_in_threadpool(
        _sessions(request).user_for_session,
        session_token, now=_now(settings).isoformat(timespec="seconds"),
    )
    if user is not None and user.get("auth_source") == "hr_database":
        try:
            service = (await run_in_threadpool(runtime_state, request)).worker_auth
            external_id = user.get("external_id") or ""
            force = request.method not in {"GET", "HEAD", "OPTIONS"}
            available = service.cached_session_identity_available(external_id, force=force)
            if available is None:
                available = await authentication_requests.run_sync(
                    service.session_identity_available, external_id, force=force, _request=request,
                )
        except WorkerAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="HR人员数据库暂时不可用，请稍后重试") from exc
        if not available:
            await run_in_threadpool(_sessions(request).revoke_user_sessions, user["user_id"])
            user = None
    if user is not None and not sql_request_cancellations.set_owner(
        current_request_id.get(), cancellation_owner(user.get("user_id"), session_token),
    ):
        raise HTTPException(status_code=409, detail="请求标识已在当前会话使用，请重新发起请求")
    return user


def require_user(request: Request, user: dict | None = Depends(optional_user)) -> dict:
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="请先登录",
            headers=SESSION_EXPIRED_HEADER,
        )
    if user["role"] == "member":
        authorize_member(request, user)
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["role"] not in {"admin", "member"}:
        raise HTTPException(status_code=403, detail="只有管理员可以执行此操作")
    return user


def require_worker(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "worker":
        raise HTTPException(status_code=403, detail="只有工人账号可以确认任务")
    return user


def _verify_current_admin_password(
    request: Request,
    admin: dict,
    password: SecretStr,
) -> None:
    plaintext = password.get_secret_value()
    if admin.get("auth_source") == "hr_database":
        try:
            directory = runtime_state(request).worker_auth
            person = directory.find_person(admin.get("external_id") or "")
            if person is None:
                raise AuthenticationError("HR人员不存在或账号不可用")
            identity = directory.authenticate(person["group_no"], plaintext)
        except AuthenticationError as exc:
            raise HTTPException(status_code=401, detail="当前管理员密码错误") from exc
        except WorkerAuthenticationUnavailableError as exc:
            event(logger, logging.ERROR, '登录依赖的身份数据源不可用', error_code='LOGIN_SOURCE_UNAVAILABLE',
                  incident=True, exc_info=True)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not secrets.compare_digest(
            str(identity.get("external_id") or ""),
            str(admin.get("external_id") or ""),
        ):
            raise HTTPException(status_code=401, detail="当前管理员密码错误")
        return

    if not _users(request).verify_local_user_password(
        admin["user_id"], plaintext
    ):
        raise HTTPException(status_code=401, detail="当前管理员密码错误")


@status_router.get('/status', response_model=None, responses={200: {'model': ApiEnvelope[AuthStatus]}})
@router.get('/status', response_model=None, responses={200: {'model': ApiEnvelope[AuthStatus]}})
def auth_status(request: Request, user: dict | None = Depends(optional_user)) -> dict:
    return _envelope(
        request,
        {
            "setup_required": _users(request).admin_count() == 0,
            "worker_database_auth_enabled": request_settings(request).worker_database_auth_enabled,
            "sso_enabled": request_settings(request).sso_enabled,
            "authenticated": user is not None,
            "user": user,
        },
    )


@authentication_requests.route(router.get('/sso/login', response_class=RedirectResponse, status_code=302))
def sso_login(request: Request, return_to: str = '/') -> RedirectResponse:
    service = application_state(request).sso
    try:
        login = service.begin(return_to, request.cookies.get(SSO_BROWSER_COOKIE))
    except SsoError as exc:
        return RedirectResponse('/login?' + urlencode({'sso_error': exc.code}), status_code=302,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
    response = RedirectResponse(login.url, status_code=302,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
    response.set_cookie(SSO_BROWSER_COOKIE, login.browser, max_age=300, httponly=True,
                        secure=request_settings(request).auth_cookie_secure, samesite='lax', path='/api/v1/auth/sso')
    return response


@authentication_requests.route(router.get('/sso/callback', response_class=RedirectResponse, status_code=302))
def sso_callback(request: Request) -> RedirectResponse:
    settings = request_settings(request)
    try:
        service = application_state(request).sso
        if any(len(request.query_params.getlist(key)) > 1 for key in ('code', 'state', 'error')):
            raise SsoError('state')
        result = service.finish(state=request.query_params.get('state', ''),
            browser=request.cookies.get(SSO_BROWSER_COOKIE, ''), code=request.query_params.get('code', ''),
            error=request.query_params.get('error', ''), worker_auth=runtime_state(request).worker_auth,
            session_hours=settings.auth_session_hours)
    except SsoError as exc:
        if exc.code in ('state', 'token', 'unavailable'):
            event(logger, logging.WARNING, 'SSO 回调校验或身份交换失败',
                  error_code='SSO_' + exc.code.upper(), incident=True)
        return RedirectResponse('/login?' + urlencode({'sso_error': exc.code}), status_code=302,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
    response = RedirectResponse(result.return_to, status_code=302,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
    _set_session_cookie(response, result.token, settings)
    return response


def _login_response(request: Request, response: Response, settings: Settings, user_id: str, now: datetime) -> dict:
    token, expires_at = _sessions(request).create_session(
        user_id, now=now, hours=settings.auth_session_hours
    )
    user = _sessions(request).user_for_session(token, now=now.isoformat(timespec="seconds"))
    if user is None:
        raise HTTPException(401, detail="账号权限已变化，请重新登录")
    _set_session_cookie(response, token, settings)
    return _envelope(request, {"user": user, "expires_at": expires_at})


@authentication_requests.route(router.post("/bootstrap"))
def bootstrap(payload: BootstrapRequest, request: Request, response: Response) -> dict:
    settings = request_settings(request)
    now = _now(settings)
    try:
        user = _users(request).bootstrap_admin(
            username=payload.username,
            display_name=payload.display_name,
            password=payload.password,
            now=now.isoformat(timespec="seconds"),
        )
    except (AuthenticationError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _login_response(request, response, settings, user["user_id"], now)


@authentication_requests.route(router.post("/login"))
def login(payload: LoginRequest, request: Request, response: Response) -> dict:
    settings = request_settings(request)
    try:
        local_user = _users(request).authenticate(
            payload.username, payload.password
        )
    except AuthenticationError:
        user = None
    else:
        user = local_user if not settings.worker_database_auth_enabled or local_user["role"] == "admin" else None

    if user is None and settings.worker_database_auth_enabled:
        try:
            identity = runtime_state(request).worker_auth.authenticate(
                payload.username, payload.password
            )
        except AuthenticationError as exc:
            raise HTTPException(status_code=401, detail="账号或密码错误") from exc
        except WorkerAuthenticationUnavailableError as exc:
            event(logger, logging.ERROR, '登录依赖的身份数据源不可用', error_code='LOGIN_SOURCE_UNAVAILABLE',
                  incident=True, exc_info=True)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        user = _users(request).upsert_external_worker(
            **identity,
            skip_unchanged=False,
            now=_now(settings).isoformat(timespec="seconds"),
        )

    if user is None:
        raise HTTPException(status_code=401, detail="账号或密码错误")

    now = _now(settings)
    return _login_response(request, response, settings, user["user_id"], now)


@authentication_requests.route(router.post("/hr-login"))
@authentication_requests.route(router.post("/worker-login", include_in_schema=False))
def worker_login(
    payload: WorkerLoginRequest,
    request: Request,
    response: Response,
) -> dict:
    settings = request_settings(request)
    try:
        identity = runtime_state(request).worker_auth.authenticate(
            payload.group_no, payload.password
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except WorkerAuthenticationUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    now = _now(settings)
    user = _users(request).upsert_external_worker(
        **identity,
        skip_unchanged=False,
        now=now.isoformat(timespec="seconds"),
    )
    return _login_response(request, response, settings, user["user_id"], now)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> dict:
    _sessions(request).delete_session(session_token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return _envelope(request, {"logged_out": True})


def local_member_login_ids(request: Request) -> set[str] | None:
    """Local non-admins need an explicit SSO binding when HR replaces password login."""
    settings = request_settings(request)
    if not settings.worker_database_auth_enabled:
        return None
    return set(application_state(request).sso.bindings.values()) if settings.sso_enabled else set()


@router.get("/users")
def list_users(
    request: Request, user: dict = Depends(require_admin)
) -> dict:
    users = _users(request).list_users()
    if user["role"] == "member":
        users = [{**item, "access": None} for item in users if item["role"] == "worker" and item["active"]]
    else:
        local_ids = local_member_login_ids(request)
        for item in users:
            item["can_assign_role"] = (
                item["active"] and item["user_id"] != user["user_id"]
                and (item["auth_source"] == "hr_database" or
                     (item["role"] != "admin" and (local_ids is None or item["user_id"] in local_ids)))
            )
    return _envelope(request, {"items": users})


@authentication_requests.route(router.post("/users", status_code=201))
def create_user(
    payload: UserCreateRequest,
    request: Request,
    _: dict = Depends(require_admin),
) -> dict:
    if request_settings(request).worker_database_auth_enabled:
        raise HTTPException(status_code=409, detail="账号与管理员权限由HR数据库统一管理")
    try:
        user = _users(request).create_user(
            username=payload.username,
            display_name=payload.display_name,
            password=payload.password,
            role=payload.role,
            now=_now(request_settings(request)).isoformat(timespec="seconds"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _envelope(request, user)


@authentication_requests.route(router.get("/hr-directory"))
def search_hr_directory(
    request: Request,
    query: str = Query(min_length=1, max_length=64),
    _: dict = Depends(require_admin),
) -> dict:
    try:
        people = runtime_state(request).worker_auth.search_people(query)
    except WorkerAuthenticationUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _envelope(request, {"items": people})


@router.get("/admins")
def list_admins(request: Request, _: dict = Depends(require_admin)) -> dict:
    return _envelope(request, {"items": _users(request).list_admins()})


@authentication_requests.route(router.post("/admins", status_code=201))
def grant_admin(
    payload: AdminGrantRequest,
    request: Request,
    admin: dict = Depends(require_admin),
) -> dict:
    _verify_current_admin_password(request, admin, payload.current_password)
    try:
        identity = runtime_state(request).worker_auth.find_person(payload.external_id)
    except WorkerAuthenticationUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if identity is None:
        raise HTTPException(status_code=404, detail="HR人员不存在或账号不可用")
    try:
        user = grant_external_admin(
            application_state(request).database,
            identity=identity,
            operator=admin,
            now=_now(request_settings(request)).isoformat(timespec="seconds"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _envelope(request, user)


@authentication_requests.route(router.post("/admins/{user_id}/revoke"))
def revoke_admin(
    user_id: str,
    payload: AdminRevokeRequest,
    request: Request,
    admin: dict = Depends(require_admin),
) -> dict:
    _verify_current_admin_password(request, admin, payload.current_password)
    try:
        user = revoke_external_admin(
            application_state(request).database,
            user_id,
            operator=admin,
            now=_now(request_settings(request)).isoformat(timespec="seconds"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _envelope(request, user)
