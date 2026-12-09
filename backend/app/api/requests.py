from __future__ import annotations

import re

from fastapi.exceptions import HTTPException
from fastapi.param_functions import Depends
from fastapi.routing import APIRouter
from starlette.requests import Request

from app.api.auth import SESSION_COOKIE, require_user
from app.core.request_cancellation import (
    cancellation_owner, cancellation_session_scope, sql_request_cancellations,
)


router = APIRouter(prefix="/api/v1/requests", tags=["requests"])
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")


@router.post("/{request_id}/cancel")
def cancel_request(
    request: Request,
    request_id: str,
    _user: dict = Depends(require_user),
) -> dict:
    if not REQUEST_ID_PATTERN.fullmatch(request_id):
        raise HTTPException(status_code=400, detail="请求标识无效")
    # Always return accepted so the endpoint does not disclose whether another
    # request is currently running.
    owner = cancellation_owner(_user.get("user_id"), request.cookies.get(SESSION_COOKIE))
    sql_request_cancellations.cancel_owned(
        request_id, owner, cancellation_session_scope(request.cookies.get(SESSION_COOKIE)),
    )
    return {
        "success": True,
        "data": {"accepted": True},
        "request_id": request.state.request_id,
    }
