from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.modules.welding.models import WeldingQuery
from app.modules.welding.production_report import read_production_welding
from app.modules.welding.service import WeldingService
from app.runtime.application import build_runtime
from tests.site import isolated_site
from tests.welding_source import seed_shift, welding_source

DAY = date(2026, 8, 18)


def test_joint_work_counts_once_but_distinct_jobs_on_one_part_both_contribute(
    welding: WeldingService,
) -> None:
    report = welding.read_for_export("jobs", WeldingQuery(start=DAY, end=DAY), row_limit=100)
    summary = report["summary"]
    assert (summary["job_count"], summary["involved_part_count"]) == (2, 1)
    assert (summary["weld_length_m"], summary["working_hours"]) == (4, 0.75)
    assert summary["wrap_length_m"] == 0
    assert len(report["items"]) == 2


def test_second_participant_can_find_shared_job_by_its_device_number(welding: WeldingService) -> None:
    query = WeldingQuery(start=DAY, end=DAY, device_no=1)
    selected = welding.read_for_export("jobs", query, row_limit=100)
    assert selected["summary"]["weld_length_m"] == 2.5
    assert len(selected["items"]) == 1


def test_job_ending_at_midnight_belongs_to_following_day(welding: WeldingService) -> None:
    day = date(2026, 8, 19)
    query = WeldingQuery(start=day, end=day)
    rows = welding.read_for_export("jobs", query, row_limit=100)["items"]
    assert [row["serial_number"] for row in rows] == ["NIGHT-002"]


def test_workpiece_range_keeps_totals_across_pages_and_shared_station_drilldown(welding: WeldingService) -> None:
    query = WeldingQuery(start=date(2026, 7, 21), end=date(2026, 8, 19), page_size=1, sort_by="length")
    welding.refresh_summary("page:workpieces", query.model_dump(mode="json"))
    first = welding.workpieces_page(query)
    assert first["total"] == 2
    assert first["summary"]["job_count"] == 3
    assert first["summary"]["weld_length_m"] == 7
    assert [(row["production_month"], row["job_count"]) for row in first["monthly"]] == [
        ("2026-08", 3), ("2026-07", 0),
    ]
    assert [(row["project_status"], row["weld_length_m"]) for row in first["project_output"]] == [
        ("linked", 4), ("unassigned", 3),
    ]
    assert sum(row["job_count"] for row in first["speed_distribution"]) == 3
    (part,) = first["items"]
    assert (part["serial_number"], part["job_count"]) == ("BROWSER-WELD-001", 2)
    details = welding.workpiece_jobs_from_snapshot(query, part["serial_number"], first["workpiece_snapshot_version"], 1, 10)
    assert details["total"] == len(details["items"]) == 2

    second_query = query.model_copy(update={"page": 2})
    welding.refresh_summary("page:workpieces", second_query.model_dump(mode="json"))
    second = welding.workpieces_page(second_query)
    assert second["items"][0]["serial_number"] == "NIGHT-002"
    welding.refresh_summary("page:jobs", query.model_dump(mode="json"))
    jobs = welding.page("jobs", query)
    for field in ("summary", "daily", "equipment", "device_distribution", "speed_distribution", "monthly", "project_output"):
        assert first[field] == second[field] == jobs[field], field

    station = query.model_copy(update={"device_no": 1, "project_no": "BROWSER-WELD"})
    welding.refresh_summary("page:workpieces", station.model_dump(mode="json"))
    selected = welding.workpieces_page(station)
    assert selected["summary"]["job_count"] == 1
    assert selected["items"][0]["weld_length_m"] == 2.5


def test_cross_year_range_counts_a_serial_once_overall_and_once_per_active_month(tmp_path: Path) -> None:
    def seed_year(cursor):
        seed_shift(cursor)
        cursor.execute("""INSERT INTO weld_info_table
            (id,serial_number,device_no,robot_no,weld_type,weld_lenght,used_time,start_time,end_time,state,update_date)
            VALUES (5,'BROWSER-WELD-001',0,1,1,1000,60,'2025-08-18 23:59:00','2025-08-19 00:00:00',0,'2025-08-19 00:00:00'),
                   (6,'BAD-DATE',0,1,1,3000,60,'2026-02-28 10:00:00','2026-02-29 10:01:00',0,'2026-03-01 00:00:00')""")

    with (
        welding_source(seed=seed_year) as source,
        isolated_site(tmp_path, source) as site,
        closing(build_runtime(site.deployment, role="worker")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        service = runtime.database_runtime.current_context.lines["welding"].service
        query = WeldingQuery(start=date(2025, 8, 19), end=date(2026, 8, 19))
        for kind in ("workpieces", "jobs", "monthly", "daily"):
            service.refresh_summary(f"page:{kind}", query.model_dump(mode="json"))
        page = service.workpieces_page(query)
        assert page["total"] == 2
        assert page["summary"]["job_count"] == 4
        assert page["summary"]["weld_length_m"] == 8
        assert page["summary"]["invalid_time_rows"] == 1
        assert len(page["monthly"]) == 13
        assert [(m["production_month"], m["involved_part_count"]) for m in page["monthly"] if m["job_count"]] == [
            ("2026-08", 2), ("2025-08", 1),
        ]
        assert page["monthly"] == service.fetch_summary("page:monthly", query).payload["rows"]
        assert page["monthly"] == service.page("jobs", query)["monthly"]
        assert page["summary"] == service.page("equipment", query)["summary"]
        assert page["summary"] == service.read_for_export("jobs", query, row_limit=100)["summary"]


def test_comprehensive_welding_compares_overlapping_windows_and_excludes_the_end(welding: WeldingService) -> None:
    start = datetime(2026, 8, 18, tzinfo=ZoneInfo("Asia/Shanghai"))
    day = (start, start + timedelta(days=1))
    previous = (start - timedelta(days=1), start)
    morning = (start, start + timedelta(hours=12))
    comparisons = [("本日", "前日", day, previous, morning)]
    section = read_production_welding(welding, day, comparisons, timedelta(hours=1), 2)
    assert (section["task_count"], section["parts"], section["length"]) == (2, 1, 4)
    (comparison,) = section["comparisons"]
    assert comparison["previous_totals"]["weld_length_m"] == 0
    assert comparison["comparable_totals"]["weld_length_m"] == 2.5
    with pytest.raises(ValueError, match="超过综合报表明细上限"):
        read_production_welding(welding, day, comparisons, timedelta(hours=1), 1)


def test_project_totals_cover_every_page_but_never_guess_ambiguous_ownership(tmp_path: Path) -> None:
    def seed_projects(cursor):
        seed_shift(cursor)
        cursor.execute("""INSERT INTO weld_part_info_table (id,serial_number,project_no,project_name,update_date)
            VALUES (2,'DUP','P1','一号','2026-08-18 09:00:00'),(3,'DUP','P2','二号','2026-08-18 09:00:00')""")
        cursor.execute("""INSERT INTO weld_info_table
            (id,serial_number,device_no,robot_no,weld_type,weld_lenght,used_time,start_time,end_time,state,update_date)
            VALUES (5,'DUP',0,1,1,1000,600,'2026-08-18 09:00:00','2026-08-18 09:10:00',0,'2026-08-18 09:11:00')""")

    with (
        welding_source(seed=seed_projects) as source,
        isolated_site(tmp_path, source) as site,
        closing(build_runtime(site.deployment, role="worker")) as runtime,
        runtime.configuration_runtime.operation(),
    ):
        service = runtime.database_runtime.current_context.lines["welding"].service
        query = WeldingQuery(start=DAY, end=date(2026, 8, 19), page_size=1)
        service.refresh_summary("page:jobs", query.model_dump(mode="json"))
        first = service.page("jobs", query)
        second = service.page("jobs", query.model_copy(update={"page": 2}))
        assert first["items"] != second["items"]
        assert first["project_output"] == second["project_output"]
        assert {
            row["project_status"]: (row["project_no"], row["weld_length_m"], row["involved_part_count"])
            for row in first["project_output"]
        } == {"linked": ("BROWSER-WELD", 4, 1), "unassigned": (None, 3, 1), "ambiguous": (None, 1, 1)}
        service.refresh_summary("page:workpieces", query.model_dump(mode="json"))
        assert service.workpieces_page(query)["project_output"] == first["project_output"]
        filtered = query.model_copy(update={"project_no": "BROWSER-WELD", "device_no": 1})
        service.refresh_summary("page:jobs", filtered.model_dump(mode="json"))
        selected = service.page("jobs", filtered)
        (project,) = selected["project_output"]
        assert (project["project_no"], project["weld_length_m"], project["involved_part_count"]) == (
            "BROWSER-WELD",
            2.5,
            1,
        )
