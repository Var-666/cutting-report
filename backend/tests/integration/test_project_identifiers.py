from collections import Counter
from datetime import date

import pytest

from app.models.domain import ReportFilter
from tests.cutting_sql_fixtures import cutting_query_service, detail_records


DAY = date(2026, 10, 29)
SOURCES = ["summary_base", "workshop", "equipment", "leadership_report", "leadership_projects", "list_projects", "list_ships"]
ROWS = [(None, "CMYZ0170"), ("", " CMYZ0170 "), ("   ", "CMYZ0170"),
        (" NAME-P ", "OTHER-CODE"), ("NAME-ONLY", None), (None, None), (" ", " ")]
EXPECTED = ["CMYZ0170", "CMYZ0170", "CMYZ0170", "NAME-P", "NAME-ONLY", None, None]


def project_service(rows):
    return cutting_query_service([
        (str(i), DAY.isoformat(), '2026-10-29 01:00:00', '2026-10-29 02:00:00', name, code)
        for i, (name, code) in enumerate(rows)
    ])


@pytest.mark.parametrize("source", SOURCES)
def test_project_number_falls_back_to_code_without_replacing_existing_name(source):
    service = project_service(ROWS)
    filters = ReportFilter(report_date=DAY)
    if source in SOURCES[:3]:
        records = detail_records(service, source, filters)
        assert [(r.task_id, r.project_code, r.ship_no) for r in records] == [
            (str(i), value, value) for i, value in enumerate(EXPECTED)
        ]
    elif source.startswith("list_"):
        for row, expected in zip(ROWS, EXPECTED, strict=True):
            options = getattr(project_service([row]), source)(filters)
            assert options == ([expected] if expected else [])
        assert getattr(service, source)(filters) == sorted(set(EXPECTED) - {None})
    else:
        bounds = (DAY, filters.end_exclusive)
        if source == "leadership_report":
            _, projects = service.repository.leadership_result_sets(*bounds)
        else:
            projects = service.repository.report_rows("leadership_projects.sql", bounds)
        assert {row["project_name"]: row["task_count"] for row in projects} == Counter(
            value or "未标注工程" for value in EXPECTED
        )


@pytest.mark.parametrize("source", SOURCES[:3])
@pytest.mark.parametrize("project,ship,expected_count", [(None, None, 7), ("CMYZ0170", None, 3),
    (None, "CMYZ0170", 3), ("CMYZ0170", "CMYZ0170", 3), ("OTHER-CODE", None, 0), ("NAME-P", "CMYZ0170", 0)])
def test_project_and_ship_filters_use_the_same_displayed_number(source, project, ship, expected_count):
    filters = ReportFilter(report_date=DAY, project_code=project, ship_no=ship)
    records = detail_records(project_service(ROWS), source, filters)
    assert len(records) == expected_count
    if project or ship:
        assert all(row.project_code == row.ship_no == (project or ship) for row in records)
