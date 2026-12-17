"""Small lifecycle substitute for automation loop unit tests; PostgreSQL is covered separately."""
from contextlib import nullcontext
from types import SimpleNamespace
from dataclasses import replace
from threading import Lock
from app.automation_worker import AutomationProcess
from tests.runtime_factories import make_application_runtime
from app.modules.automation.runtime import StaticAutomationSettings


class ChangingAutomationSettings:
    """Unit-only publisher: a delivery snapshots one immutable settings object and revision."""
    def __init__(self, settings):
        self._snapshot = (settings, 1)
        self._lock = Lock()

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def apply(self, **changes):
        with self._lock:
            settings, revision = self._snapshot
            self._snapshot = (replace(settings, **changes), revision + 1)


def automation_process(settings, service, runtime=None, *, recover=lambda: None):
    service.delivery = SimpleNamespace(process_next_email=service.process_next_email)
    publication = SimpleNamespace(services=SimpleNamespace(settings=settings))
    state = make_application_runtime(automation_service=service,automation_runtime=runtime or StaticAutomationSettings(settings),
        configuration_runtime=SimpleNamespace(inspect=lambda: (publication, None), operation=nullcontext,
                                              close=lambda *, on_drained: on_drained()),
        automation=SimpleNamespace(deliveries=SimpleNamespace(recover_interrupted_deliveries=recover)),
        coordination=SimpleNamespace(acquire=lambda *a,**kw:'test-owner',renew=lambda *a,**kw:True,release=lambda *a:None),
        configuration_diagnostics=SimpleNamespace(heartbeat=lambda: {}),
        database=SimpleNamespace(identity='fixture', close=lambda:None),database_runtime=SimpleNamespace(close=lambda:None))
    process = AutomationProcess(state)
    return process
