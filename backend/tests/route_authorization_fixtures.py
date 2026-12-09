from fastapi.routing import APIRoute
from app.config import Settings
from app.main import app


settings = Settings()


ADMIN_PREFIXES = (
    "/api/v1/reports",
    "/reports/",
    "/api/v1/options",
    "/api/v1/database",
    "/api/v1/configuration",
    "/api/v1/designer",
    "/api/v1/leadership-report",
    "/api/v1/equipment-report",
    "/api/v1/energy-report",
    "/api/v1/analysis",
    "/api/v1/alarms",
    "/api/v1/llm-usage",
    "/api/v1/automation",
    "/api/v1/cutting",
    "/api/v1/conditions",
)


def _dependency_calls(route: APIRoute) -> set:
    return {dependency.call for dependency in route.dependant.dependencies}


def _api_routes() -> list[APIRoute]:
    routes: list[APIRoute] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            routes.append(route)
        elif hasattr(route, "original_router"):
            routes.extend(
                nested
                for nested in route.original_router.routes
                if isinstance(nested, APIRoute)
            )
    return routes


def _route(path: str, method: str) -> APIRoute:
    return next(
        route
        for route in _api_routes()
        if route.path == path
        and method in route.methods
    )


class _SessionStub:
    def __init__(self, user=None) -> None:
        self.user = user

    def user_for_session(self, _token, *, now):
        return self.user
