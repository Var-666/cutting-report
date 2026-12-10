"""Verified PostgreSQL admin fixtures with a deterministic clock and genuine operation leases."""
from contextlib import contextmanager
from itertools import count

from app.runtime.application import build_runtime
from tests.verified_role_fixtures import verified_deployment
from tests.web_fixtures import embedded_app, request_for


def role_runtime(settings, role='web'):
    return build_runtime(verified_deployment(settings), role=role, clock=count(0, 10).__next__)


def observe(runtime):
    runtime.configuration_runtime.poll()
    return runtime.configuration_runtime.inspect()[0].services


@contextmanager
def pinned_request(runtime):
    app = embedded_app()
    app.state.runtime = runtime
    request = request_for(app)
    observer = runtime.configuration_runtime
    with observer.operation():
        request.state.configuration_lease = observer.bound()
        yield request


def mount_lease(app, runtime):
    @app.middleware('http')
    async def configuration_boundary(request, call_next):
        observer = runtime.configuration_runtime
        with observer.operation():
            request.state.configuration_lease = observer.bound()
            return await call_next(request)
