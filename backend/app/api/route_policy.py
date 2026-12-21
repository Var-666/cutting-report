"""Resolve the matched route's policy before body parsing, dependencies and admission."""
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, Literal, TypedDict, TypeVar, Unpack

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.runtime import runtime_state
from app.api.validation import Validation
from app.core.operations_logging import operation_context
from app.core.sql_capacity import SqlIdentity, sql_identity
from app.device_config import ProductionLineType


SqlScope = Literal['none', 'line', 'file_source']
Endpoint = TypeVar('Endpoint', bound=Callable[..., Any])


@dataclass(frozen=True)
class RoutePolicy:
    sql_scope: SqlScope
    line_types: tuple[ProductionLineType, ...] = ()
    validation: Validation = Validation.SAFE_DETAIL
    historical: bool = False


class RouteOverrides(TypedDict, total=False):
    sql_scope: SqlScope
    validation: Validation
    historical: bool


def endpoint_policy(**overrides: Unpack[RouteOverrides]) -> Callable[[Endpoint], Endpoint]:
    """Override a router default on an individual endpoint, before FastAPI registers it."""
    def decorate(endpoint: Endpoint) -> Endpoint:
        setattr(endpoint, '__route_overrides__', overrides)
        return endpoint
    return decorate


def allows_history(request: Request) -> bool:
    route = request.scope.get('route')
    return request.method == 'GET' and isinstance(route, PolicyRoute) and route.policy.historical


def _identity(request: Request, policy: RoutePolicy) -> SqlIdentity | None:
    """None denies a line header. An empty identity still runs all normal role checks."""
    header = request.headers.get('X-Production-Line')
    if not (header and policy.line_types) and policy.sql_scope == 'none':
        return SqlIdentity()
    context = runtime_state(request)
    if header and policy.line_types:
        try:
            config = context.catalog.get(header)
        except ValueError:
            return None
        if config.type not in policy.line_types or not (config.enabled or allows_history(request)):
            return None
    if policy.sql_scope == 'file_source':
        return SqlIdentity(source_key=context.settings.file_source_key)
    if policy.sql_scope == 'line':
        selected = header or request.query_params.get('device_id')
        line = context.lines.get(selected) if selected else None
        if line is not None:
            return SqlIdentity(line.config.id, line.config.source_key)
    return SqlIdentity()


class PolicyRoute(APIRoute):
    default_policy: RoutePolicy

    @cached_property
    def policy(self) -> RoutePolicy:
        overrides = getattr(self.endpoint, '__route_overrides__', None)
        return replace(self.default_policy, **overrides) if overrides else self.default_policy

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        policy = self.policy

        async def handle(request: Request) -> Response:
            request.state.validation = policy.validation
            identity = _identity(request, policy)
            if identity is None:
                return JSONResponse(status_code=403, content={
                    'success': False, 'error': {'code': 'LINE_CAPABILITY_DENIED', 'message': '当前产线不支持此功能'},
                })
            # Middleware and exception handlers run outside the route's ContextVar scope.
            request.state.sql_identity = identity
            with sql_identity(identity.line_id, identity.source_key), operation_context(
                line_id=identity.line_id, source_id=identity.source_key,
            ):
                return await handler(request)

        return handle


def scoped_route(sql_scope: SqlScope, *, line_types: tuple[ProductionLineType, ...] = (),
                 validation: Validation = Validation.SAFE_DETAIL) -> type[PolicyRoute]:
    class ScopedRoute(PolicyRoute):
        default_policy = RoutePolicy(sql_scope, line_types, validation)
    return ScopedRoute
