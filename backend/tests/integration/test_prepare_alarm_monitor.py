"""The reset command must preserve the configured Cutter01 monitoring window."""
from dataclasses import replace
import pytest

from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.verified_role_fixtures import verified_deployment
from app.database.source_registry import DatabaseSourceRegistry
from app.modules.alarms.repository import AlarmRepository
from scripts import prepare_alarm_monitor


def test_monitoring_window_preview_and_apply_reset_cursor(monkeypatch, tmp_path, postgres_state) -> None:
    configured = state_settings(configuration(tmp_path, real=True), postgres_state)
    repository = AlarmRepository(postgres_state[0], machine_no="Cutter01", source_name="Cutter01:" + DatabaseSourceRegistry.from_json(configured.database_sources_json).connection_identity("cutting-production"))
    repository.initialize()

    class Source:
        def __init__(self, _settings, *, client):
            pass

        def latest_id(self):
            return 43224

    monkeypatch.setattr(prepare_alarm_monitor, "SqlServerAlarmSource", Source)
    monkeypatch.setattr("sys.argv", ["prepare_alarm_monitor.py", "--device-id", "Cutter01"])
    assert prepare_alarm_monitor.main(deployment=verified_deployment(configured)) == 0
    assert repository.get_sync_state()["last_success_at"] is None

    monkeypatch.setattr("sys.argv", ["prepare_alarm_monitor.py", "--device-id", "Cutter01", "--apply"])
    from app.database.coordination import CoordinationRepository
    coordination = CoordinationRepository(postgres_state[0])
    owner = coordination.acquire('worker:another-consumer', ttl=30)
    with pytest.raises(RuntimeError, match='所有后台角色'):
        prepare_alarm_monitor.main(deployment=verified_deployment(configured))
    coordination.release('worker:another-consumer', owner)
    assert prepare_alarm_monitor.main(deployment=verified_deployment(configured)) == 0
    state = repository.get_sync_state()
    assert state["last_alarm_id"] == 0
    assert state["last_success_at"] is None
    assert state["monitor_start_at"] == "2026-09-29 00:00:00"
    assert repository.list_incidents(None) == []


def test_monitoring_window_reset_requires_known_device(monkeypatch, tmp_path, postgres_state) -> None:
    configured = state_settings(configuration(tmp_path, real=True), postgres_state)
    monkeypatch.setattr("sys.argv", ["prepare_alarm_monitor.py", "--device-id", "missing", "--apply"])
    try:
        prepare_alarm_monitor.main(deployment=verified_deployment(configured))
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("错误的设备配置不得推进告警游标")
    assert not list(tmp_path.rglob("*.db"))
