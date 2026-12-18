from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.modules.alarms.monitoring import AlarmMonitorService
from tests.alarm_fixtures import alarm_repository, TZ, alarm, alarm_reporter


class PollingSource:
    def __init__(self):
        self.rows = []

    def latest_id(self):
        return max([1, *(row["alarm_info_id"] for row in self.rows)])

    def fetch_new(self, after, through, limit):
        return [r for r in self.rows if after < r["alarm_info_id"] <= through][:limit]

    def fetch_recent(self, *_args):
        return []

    def fetch_by_ids(self, ids):
        return [r for r in self.rows if r["alarm_info_id"] in ids]


def polling_service(repository, source, tmp_path, *, start="2026-09-29 00:00:00", batch_size=500):
    settings = SimpleNamespace(alarm_monitor_batch_size=batch_size, alarm_retention_days=30,
                               alarm_monitor_start_at=start, alarm_report_enabled=True,
                               alarm_reopen_debounce_minutes=10)
    analyzer = Mock()
    analyzer.analyze.return_value = {
        "summary": "暂无告警分析结论", "overall_risk": "warning", "limitations": [],
        "facts": [], "findings": [], "actions": [],
    }
    return AlarmMonitorService(settings, repository, source, analyzer, alarm_reporter(tmp_path))


def test_recent_recheck_does_not_skip_incremental_backlog(state_database, tmp_path):
    repository = alarm_repository(state_database)
    now = datetime(2026, 9, 30, 9, 0, tzinfo=TZ)
    rows = [alarm(i, start_time="2026-09-28 09:00:00") for i in range(1, 22)]
    rows.append(alarm(22, start_time="2026-09-30 08:00:00"))

    class Source:
        def latest_id(self):
            return 22

        def fetch_new(self, after, through, limit):
            return [r for r in rows if after < r["alarm_info_id"] <= through][:limit]

        def fetch_recent(self, after, through, start, end, limit):
            return [r for r in rows if after < r["alarm_info_id"] <= through
                    and start <= r["start_time"] <= end][:limit]

        def fetch_by_ids(self, ids):
            return [r for r in rows if r["alarm_info_id"] in ids]

    service = polling_service(repository, Source(), tmp_path, start="2026-09-01 00:00:00", batch_size=1)
    service.run_once(now)
    assert repository.get_cursor() == 20  # 22 is supplemental; 21 is still unscanned.
    restarted = alarm_repository(repository.database)
    service.repository = restarted
    service.run_once(now + timedelta(minutes=5))
    assert restarted.get_cursor() == 22
    with restarted.connect() as connection:
        ids = {r["source_alarm_id"] for r in connection.execute("SELECT source_alarm_id FROM alarm_source_events")}
    assert ids == set(range(1, 23))
    assert len(restarted.reports.list_reports()) == 1


@pytest.mark.parametrize("initially_enabled", [True, False])
def test_monitor_calls_model_and_reporter_only_for_unreported_problem(state_database, tmp_path, initially_enabled) -> None:
    repository = alarm_repository(state_database)

    source = PollingSource()
    service = polling_service(repository, source, tmp_path, start="2026-09-09 00:00:00")
    service.settings.alarm_report_enabled = initially_enabled
    now = datetime(2026, 9, 9, 9, 0, tzinfo=TZ)
    bootstrap = service.run_once(now)
    source.rows.append(alarm(2))
    if not initially_enabled:
        now += timedelta(minutes=5)
        paused = service.run_once(now)
        assert paused["sync_status"] == "completed" and paused["report_status"] == "disabled"
        assert repository.get_cursor() == 2
        assert len(repository.reports.list_unreported_incidents()) == 1
        assert not repository.reports.list_reports() and service.analyzer.analyze.call_count == 0
        service.settings.alarm_report_enabled = True
    first = service.run_once(now + timedelta(minutes=5))
    second = service.run_once(now + timedelta(minutes=10))

    assert bootstrap["report_id"] is None
    assert first["report_id"]
    assert second["report_id"] is None
    assert service.analyzer.analyze.call_count == 1
    assert len(list(service.report_service.settings.reports_dir.rglob("*.pdf"))) == 1


def test_first_start_backfills_only_the_configured_monitoring_window(state_database, tmp_path) -> None:
    repository = alarm_repository(state_database)

    source = Mock()
    source.latest_id.return_value = 900
    source.fetch_new.return_value = [alarm(899, start_time="2026-09-29 08:00:00")]
    source.fetch_recent.return_value = source.fetch_by_ids.return_value = []
    service = polling_service(repository, source, tmp_path)
    service.analyzer.analyze.return_value["overall_risk"] = "high"

    result = service.run_once(datetime(2026, 9, 29, 9, 0, tzinfo=TZ))

    assert result["report_id"]
    source.fetch_new.assert_called_once()
    assert repository.get_cursor() == 900
    assert repository.get_sync_state()["monitor_start_at"] == "2026-09-29 00:00:00"
    assert len(repository.list_incidents(None)) == 1


def test_recent_recheck_captures_late_rows_once_and_applies_delayed_updates(state_database,
    tmp_path,
) -> None:
    repository = alarm_repository(state_database)
    now = datetime(2026, 9, 30, 9, 0, tzinfo=TZ)
    repository.configure_monitoring_window("2026-09-29 00:00:00")
    repository.ingest(
        [],
        now=now - timedelta(minutes=5),
        cursor=100,
        debounce_minutes=10,
        monitor_start_at="2026-09-29 00:00:00",
    )

    class Source:
        def __init__(self):
            self.row = alarm(50, start_time="2026-09-30 02:41:26")
            self.recent_calls = []

        def latest_id(self):
            return 100

        def fetch_new(self, after_id, _through_id, _limit):
            assert after_id == 100
            return []

        def fetch_recent(self, after_id, through_id, start_at, end_at, limit):
            self.recent_calls.append((after_id, through_id, start_at, end_at, limit))
            return [dict(self.row)] if after_id < 50 else []

        def fetch_by_ids(self, ids):
            return [dict(self.row)] if 50 in ids else []

    source = Source()
    service = polling_service(repository, source, tmp_path)

    first = service.run_once(now)
    source.row["remove_time"] = "2026-09-30 09:03:00"
    second = service.run_once(now + timedelta(minutes=5))
    third = service.run_once(now + timedelta(minutes=10))

    incidents = repository.list_incidents(None)
    reports = repository.reports.list_reports()
    assert first["report_status"] == "completed"
    assert second["report_status"] == "idle"
    assert third["report_status"] == "idle"
    assert source.recent_calls[0] == (
        0,
        100,
        "2026-09-29 09:00:00",
        "2026-09-30 09:00:00",
        500,
    )
    assert len(incidents) == 1
    assert incidents[0]["first_start_time"] == "2026-09-30 02:41:26"
    assert incidents[0]["first_seen_at"] == now.isoformat(timespec="seconds")
    assert incidents[0]["last_seen_at"] == (now + timedelta(minutes=5)).isoformat(
        timespec="seconds"
    )
    assert incidents[0]["status"] == "closed"
    assert len(reports) == 1
    assert reports[0]["status"] == "completed"
    assert service.analyzer.analyze.call_count == 1
    assert len(list(service.report_service.settings.reports_dir.rglob("*.pdf"))) == 1


def test_report_failure_does_not_mark_successful_alarm_sync_as_failed(state_database, tmp_path) -> None:
    repository = alarm_repository(state_database)
    now = datetime(2026, 9, 30, 9, 0, tzinfo=TZ)

    source = PollingSource()
    source.rows = [alarm(1, start_time="2026-09-30 08:55:00")]
    service = polling_service(repository, source, tmp_path)
    service.analyzer.analyze.side_effect = RuntimeError("模型服务不可用")

    first = service.run_once(now)
    source.rows = [
        alarm(
            2,
            start_time="2026-09-30 09:04:00",
            alarm_code=3103,
            description="伺服器故障",
        )
    ]
    second = service.run_once(now + timedelta(minutes=5))

    assert first["status"] == "completed"
    assert first["sync_status"] == "completed"
    assert first["report_status"] == "failed"
    assert first["report_error"] == "模型服务不可用"
    assert second["sync_status"] == "completed"
    assert second["report_status"] == "failed"
    assert len(repository.list_incidents(None)) == 2
    assert repository.get_sync_state()["last_success_at"] == (
        now + timedelta(minutes=5)
    ).isoformat(
        timespec="seconds"
    )
    assert {report["status"] for report in repository.reports.list_reports()} == {"failed"}
