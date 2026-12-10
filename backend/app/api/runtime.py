from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request

from app.config import Settings
from app.runtime.database import DatabaseServices

if TYPE_CHECKING:
    from app.runtime.application import ApplicationRuntime


def application_state(request: Request) -> ApplicationRuntime:
    try:
        return request.app.state.runtime
    except AttributeError:
        raise RuntimeError("应用运行时未装配，请在启动时设置 app.state.runtime") from None


def runtime_state(request: Request) -> DatabaseServices:
    return request.state.configuration_lease.publication.services


def request_settings(request: Request) -> Settings:
    """Return the Settings object pinned to this request's database snapshot."""
    return runtime_state(request).settings


CurrentSettings = Annotated[Settings, Depends(request_settings)]


def request_automation_settings(request: Request) -> Settings:
    return request.state.configuration_lease.publication.automation_settings
