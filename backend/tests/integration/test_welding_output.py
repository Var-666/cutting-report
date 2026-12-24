from contextlib import closing
from datetime import date
from pathlib import Path

from app.modules.welding.models import WeldingQuery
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
        filtered = query.model_copy(update={"project_no": "BROWSER-WELD", "device_no": 1})
        service.refresh_summary("page:jobs", filtered.model_dump(mode="json"))
        selected = service.page("jobs", filtered)
        (project,) = selected["project_output"]
        assert (project["project_no"], project["weld_length_m"], project["involved_part_count"]) == (
            "BROWSER-WELD",
            2.5,
            1,
        )
