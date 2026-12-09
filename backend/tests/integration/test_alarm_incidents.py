from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from psycopg.errors import CheckViolation

from app.database.postgres import PostgresDatabase
from app.modules.alarms.monitoring import AlarmMonitorService
from app.modules.alarms.repository import AlarmRepository
from tests.alarm_fixtures import TZ, alarm
from tests.line_fixtures import cutting_settings


def test_alarm_closing_totals_use_calendar_week_and_month_boundaries(state_database, tmp_path):
    cfg = cutting_settings(project_root=tmp_path, alarm_monitor_start_at="2026-09-01 00:00:00")
    now = datetime(2026, 11, 18, 18, tzinfo=TZ)
    stamps = ["2026-10-31 23:59:59", "2026-11-01 00:00:00", "2026-11-15 23:59:59",
              "2026-11-16 00:00:00", "2026-11-17 17:00:00", "2026-11-18 16:59:59", "2026-11-18 17:00:00"]
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    repository.ingest([alarm(index, start_time=stamp, alarm_code=3101 + index) for index, stamp in enumerate(stamps, 1)],
                      now=now, cursor=len(stamps), debounce_minutes=10)
    service = AlarmMonitorService(cfg, repository, None, None, None)
    columns = service._closing_comparison(["20kw切割机"], now, True)
    assert [column["totals"]["incident_count"] for column in columns] == [2, 2, 4]
    assert columns[1]["start"] == datetime(2026, 11, 16, tzinfo=TZ)
    assert columns[2]["start"] == datetime(2026, 11, 1, tzinfo=TZ)
    assert columns[1]["end"] == columns[2]["end"] == datetime(2026, 11, 18, tzinfo=TZ)
    assert all(column["totals"]["incident_count"] is None for column in
               service._closing_comparison(["20kw切割机"], now, False))


def test_alarm_closing_comparison_counts_first_start_with_coverage(state_database, tmp_path):
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    now = datetime(2026, 11, 17, 17, 5, tzinfo=TZ)
    settings = cutting_settings(project_root=tmp_path, alarm_monitor_start_at="2026-11-15 17:00:00")
    rows = [
        alarm(1, start_time="2026-11-16 16:59:59", alarm_code=3101),
        alarm(2, start_time="2026-11-16T17:00:00", alarm_code=3102, description="急停"),
        alarm(3, start_time="2026-11-17 17:00:00", alarm_code=3103),
        {**alarm(4, start_time="2026-11-17 09:00:00"), "machine_no": "另一台设备"},
    ]
    repository.ingest(rows, now=now, cursor=4, debounce_minutes=10, monitor_start_at=settings.alarm_monitor_start_at)
    service = AlarmMonitorService(settings, repository, None, None, None)
    today, week, month = service._closing_comparison(["20kw切割机"], now, True)
    assert today["totals"] == dict(incident_count=1, critical_count=1, high_count=0)
    assert today["previous_totals"]["incident_count"] == 1
    assert week["totals"]["incident_count"] == 2
    assert week["previous_totals"]["incident_count"] is None
    assert month["totals"]["incident_count"] is None
    assert service._closing_comparison(["20kw切割机"], now, False)[0]["totals"]["incident_count"] is None


def test_alarm_events_and_scan_boundary_rollback_and_retry_together(postgres_state):
    database, _, migrator = postgres_state
    repository = AlarmRepository(database, source_name="production")
    repository.initialize()
    now = datetime(2026, 9, 30, 9, 0, tzinfo=TZ)
    arguments = dict(now=now, debounce_minutes=10)
    repository.ingest([], cursor=10, open_recheck_after_id=5,
                      history_recheck_after_id=6, **arguments)
    with PostgresDatabase(migrator) as schema:
        with schema.connect() as connection:
            connection.execute("ALTER TABLE alarm_source_events ADD CONSTRAINT test_reject_second_event CHECK (source_alarm_id <> 50)")
        with pytest.raises(CheckViolation, match="test_reject_second_event"):
            repository.ingest([alarm(11), alarm(50)], cursor=11,
                              open_recheck_after_id=11, history_recheck_after_id=50, **arguments)
        assert repository.get_cursor() == 10
        assert repository.get_sync_state()["open_recheck_after_id"] == 5
        assert repository.get_sync_state()["history_recheck_after_id"] == 6
        with repository.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM alarm_source_events").fetchone()['count'] == 0
        with schema.connect() as connection:
            connection.execute("ALTER TABLE alarm_source_events DROP CONSTRAINT test_reject_second_event")
    repository.ingest([alarm(11), alarm(50)], cursor=11, **arguments)
    repeated = repository.ingest([alarm(11), alarm(50)], cursor=10, **arguments)
    assert repeated["last_alarm_id"] == repository.get_cursor() == 11
    with repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM alarm_source_events").fetchone()['count'] == 2


def test_invalid_alarm_start_time_is_reported_without_skipping_ingestion(state_database, caplog):
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    now = datetime(2026, 11, 17, tzinfo=TZ)
    result = repository.ingest(
        [
            alarm(1, start_time="2026-09-09 09:00:00", remove_time="2026-09-09 09:05:00"),
            alarm(2, start_time="invalid", remove_time="2026-11-16 09:05:00"),
        ],
        now=now, cursor=2, debounce_minutes=10, expired_before=now - timedelta(days=30),
    )
    assert result["created_incidents"] == 1
    assert repository.get_cursor() == 2
    assert any(getattr(record, "operations_fields", {}).get("error_code") == "ALARM_INVALID_START_TIME"
               for record in caplog.records)


def test_same_open_problem_emits_once_and_real_recurrence_emits_again(state_database, tmp_path) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    now = datetime(2026, 9, 9, 9, 0, tzinfo=TZ)

    first = repository.ingest(
        [alarm(1)], now=now, cursor=1, debounce_minutes=10
    )
    assert first["created_incidents"] == 1
    incident = repository.reports.list_unreported_incidents()[0]
    repository.reports.reserve_report(
        proposed_report_id="alarm_report_1",
        emission_key="first",
        machine_no="20kw切割机",
        incident_ids=[incident["incident_id"]],
        now=now.isoformat(),
    )

    # A second source row with the same identity belongs to the already reported
    # open incident, even if the alarm remains active for a long time.
    repository.ingest(
        [alarm(1), alarm(2, description="切割头高度异常：当前值 18.2")],
        now=now + timedelta(hours=3),
        cursor=2,
        debounce_minutes=10,
    )
    assert repository.reports.list_unreported_incidents() == []
    assert len(repository.list_incidents(None)) == 1

    cleared = "2026-09-09 12:05:00"
    repository.ingest(
        [alarm(1, remove_time=cleared), alarm(2, remove_time=cleared)],
        now=now + timedelta(hours=3, minutes=5),
        cursor=2,
        debounce_minutes=10,
    )
    assert repository.list_incidents(None)[0]["status"] == "closed"

    # A recurrence after the debounce window is a genuinely new incident.
    recurrence_time = now + timedelta(hours=3, minutes=20)
    result = repository.ingest(
        [alarm(3)], now=recurrence_time, cursor=3, debounce_minutes=10
    )
    assert result["created_incidents"] == 1
    assert len(repository.reports.list_unreported_incidents()) == 1
    assert len(repository.list_incidents(None)) == 2


def test_recurrence_inside_debounce_window_does_not_emit_again(state_database, tmp_path) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    now = datetime(2026, 9, 9, 9, 0, tzinfo=TZ)
    repository.ingest([alarm(1)], now=now, cursor=1, debounce_minutes=10)
    incident = repository.reports.list_unreported_incidents()[0]
    repository.reports.reserve_report(
        proposed_report_id="alarm_report_1",
        emission_key="first",
        machine_no="20kw切割机",
        incident_ids=[incident["incident_id"]],
        now=now.isoformat(),
    )
    repository.ingest(
        [alarm(1, remove_time="2026-09-09 09:01:00")],
        now=now + timedelta(minutes=1),
        cursor=1,
        debounce_minutes=10,
    )
    result = repository.ingest(
        [alarm(2)], now=now + timedelta(minutes=5), cursor=2, debounce_minutes=10
    )
    assert result["created_incidents"] == 0
    assert repository.reports.list_unreported_incidents() == []


def test_failed_report_remains_visible_after_incidents_are_released_for_retry(state_database,
    tmp_path,
) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    cutoff = "2026-09-29 00:00:00"
    now = datetime(2026, 9, 29, 9, 0, tzinfo=TZ)
    repository.ingest(
        [alarm(1, start_time="2026-09-29 08:00:00")],
        now=now,
        cursor=1,
        debounce_minutes=10,
        monitor_start_at=cutoff,
    )
    current = repository.reports.list_unreported_incidents(monitor_start_at=cutoff)[0]
    repository.reports.reserve_report(
        proposed_report_id="failed-report",
        emission_key="failed-emission",
        machine_no="20kw切割机",
        incident_ids=[current["incident_id"]],
        now=now.isoformat(timespec="seconds"),
    )

    repository.reports.fail_report("failed-report", "模型输出格式错误")

    reports = repository.reports.list_reports(monitor_start_at=cutoff)
    assert repository.reports.list_unreported_incidents(monitor_start_at=cutoff)
    assert len(reports) == 1
    assert reports[0]["status"] == "failed"
    assert reports[0]["error_message"] == "模型输出格式错误"


def test_window_resync_detaches_eligible_source_row_from_older_incident(state_database, tmp_path) -> None:
    repository = AlarmRepository(state_database, source_name="production")
    repository.initialize()
    cutoff = "2026-09-29 00:00:00"
    now = datetime(2026, 9, 29, 10, 0, tzinfo=TZ)
    older = alarm(1, start_time="2026-09-28 23:55:00")
    eligible = alarm(2, start_time="2026-09-29 00:05:00")
    repository.ingest(
        [older, eligible],
        now=now,
        cursor=2,
        debounce_minutes=10,
    )
    assert len(repository.list_incidents(None)) == 1

    repository.ingest(
        [eligible],
        now=now,
        cursor=2,
        debounce_minutes=10,
        monitor_start_at=cutoff,
    )
    page = repository.page_incidents(
        monitor_start_at=cutoff,
        status=None,
        severity=None,
        page=1,
        page_size=15,
    )

    assert page["total"] == 1
    assert page["items"][0]["first_start_time"] == "2026-09-29 00:05:00"
