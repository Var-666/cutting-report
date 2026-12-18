import socket
from contextlib import nullcontext

from app.database.database_monitors import DatabaseMonitorRepository
from app.models.database_monitor import DatabaseMonitorInput
from app.services.database_monitor_service import DatabaseMonitorService
from tests.site import Site


def test_replayed_checks_do_not_confirm_an_outage_and_stale_checks_do_not_end_it(site: Site, monkeypatch):
    now = 1000
    monkeypatch.setattr("app.database.database_monitors.time", lambda: now)
    monkeypatch.setattr("app.services.database_monitor_service.time", lambda: now)
    repository = DatabaseMonitorRepository(site.db)
    service = DatabaseMonitorService(repository, "Asia/Shanghai")
    identifier = repository.save(DatabaseMonitorInput(name="生产数据库", ip="192.0.2.1", port=1433))

    def offline(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(socket, "create_connection", offline)
    for expected in ("suspect", "suspect", "down", "down"):
        service.run_once(now)
        service.run_once(now - 1)
        assert service.list()[0]["state"] == expected
        now += 60
    (event,) = repository.incidents(1, 15)["items"]
    assert (event["started_at"], event["confirmed_at"], event["failure_count"]) == (1000, 1120, 4)
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: nullcontext())
    service.run_once(now)
    assert service.list()[0]["state"] == "recovering"
    now += 181
    assert service.list()[0]["state"] == "unknown"
    service.run_once(now)
    assert service.list()[0]["state"] == "recovering"
    assert repository.incidents(1, 15)["items"][0]["ended_at"] is None
    now += 60
    service.run_once(now)
    assert service.list()[0]["state"] == "healthy"
    repository.delete(identifier)
    (closed,) = repository.incidents(1, 15)["items"]
    assert closed["incident_id"] == event["incident_id"]
    assert (closed["end_reason"], closed["ended_at"]) == ("recovered", now)
