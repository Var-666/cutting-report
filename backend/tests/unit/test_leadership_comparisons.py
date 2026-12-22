from dataclasses import asdict, replace
from datetime import date, datetime, tzinfo
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.config import Settings
from app.modules.cutting.analysis.insights import comparison_insights
from app.modules.cutting.analysis.leadership import build_context
from app.modules.reports.analysis.common import production_comparison
from app.modules.cutting.analysis.service import leadership_analysis_source_version
from app.modules.cutting.leadership import LeadershipReportService, leadership_metrics


def day(stamp: str, cut: int | None, groove: int | None = 25, *, task_count: int = 2,
        project_name: str = "P", **missing: int) -> dict:
    return dict(
        period_start=date.fromisoformat(stamp), task_count=task_count, cut_length_m=cut,
        groove_length_m=groove, work_time_seconds=5400, project_name=project_name, **missing,
    )


@pytest.fixture
def report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = Settings(project_root=tmp_path, device_id="Cutter01", report_machine_no="Cutter01",
                        data_source_mode="sqlserver")

    def fetch(*rows: dict, today: date = date(2026, 12, 21), projects: list[dict] | None = None):
        class Clock(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> datetime:
                return cls(today.year, today.month, today.day, 13, tzinfo=tz)

        monkeypatch.setattr("app.modules.cutting.leadership.datetime", Clock)
        sql = Mock()
        sql.fetch_result_sets.return_value = [rows, rows if projects is None else projects]
        return LeadershipReportService(settings, client=sql).fetch(today)
    return fetch


def test_prior_year_uses_snapshot_day_and_keeps_full_month_for_existing_reports(report):
    result = report(
        day("2026-12-21", 100), day("2025-12-01", 50), day("2025-12-21", 30),
        day("2025-12-22", 120, missing_cut_length_count=1),
    )
    assert result.year_ago_to_date_cut_length_m == 80
    assert result.year_ago_total.cut_length_m == 200


def test_february_month_end_includes_leap_day(report):
    result = report(day("2025-02-28", 100), day("2024-02-29", 80), today=date(2025, 2, 28))
    assert result.year_ago_to_date_cut_length_m == 80
    assert result.year_ago_to_date_task_count == 2


@pytest.mark.parametrize("incomplete", ["2026-12-01", "2025-12-21"])
def test_incomplete_cut_length_prevents_year_comparison(report, incomplete):
    result = report(day(incomplete, 50, missing_cut_length_count=1),
                    day("2026-12-12", 10), day("2025-12-12", 80))
    assert result.year_ago_to_date_cut_length_m is None


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("metric,other", [("cut", "groove"), ("groove", "cut")])
def test_partial_length_only_blocks_its_own_rate(report, index, metric, other):
    rows = [day("2026-12-01", 50, 25), day("2026-11-01", 100, 50)]
    rows[index][f"missing_{metric}_length_count"] = 1
    result = report(*rows)
    changes = leadership_metrics(asdict(result))["comparison_metrics"]
    assert result.current_month_total.cut_length_m == 50
    assert result.current_month_total.groove_length_m == 25
    assert changes[f"{metric}_length_m"] is None
    assert changes[f"{other}_length_m"] == -50
    assert changes["task_count"] == changes["work_time_seconds"] == 0


def test_empty_months_do_not_turn_missing_measurements_into_zero(report):
    missing = day("2026-12-01", None, None, missing_cut_length_count=2, missing_groove_length_count=2)
    total = report(missing).twelve_month_total
    assert total.task_count == 2
    assert total.cut_length_m is total.groove_length_m is None
    measured = report(missing, day("2026-11-01", 0, 25)).twelve_month_total
    assert measured.cut_length_m == 0
    assert measured.groove_length_m == 25
    empty = report().twelve_month_total
    assert empty.cut_length_m == empty.groove_length_m == 0


def test_task_yoy_uses_same_days_even_when_lengths_are_missing(report):
    result = report(
        day("2026-12-21", None, task_count=4, missing_cut_length_count=4),
        day("2025-12-21", 100, task_count=4),
        day("2025-12-31", 200, task_count=8),
    )
    assert result.year_ago_total.task_count == 12
    assert result.year_ago_to_date_cut_length_m is None
    assert result.year_ago_to_date_task_count == 4
    context = build_context(result, result.monthly_records)
    assert context["comparisons"]["task_yoy_percent"] == 0
    assert next(f["value"] for f in context["facts"] if f["id"] == "F005") == "持平 0.0%"
    legacy = replace(result, year_ago_to_date_task_count=None)
    assert build_context(legacy, legacy.monthly_records)["comparisons"]["task_yoy_percent"] is None
    assert leadership_analysis_source_version(result) != leadership_analysis_source_version(legacy)


def test_project_with_missing_length_preserves_task_share_and_measured_groove_mean(report):
    result = report(
        day("2026-12-01", 120, 40, task_count=4, missing_cut_length_count=3, missing_groove_length_count=3),
        projects=[
            day("2026-12-01", None, None, task_count=3, project_name="Alpha"),
            day("2026-12-01", 120, 40, task_count=1, project_name="Beta"),
        ],
    )
    context = build_context(result, result.monthly_records)
    facts = {fact["id"]: fact["value"] for fact in context["facts"]}
    assert "Alpha 占任务数的 75.0%" in facts["F049"]
    assert "无法计算长度占比" in facts["F049"]
    assert "有记录的 1 项任务" in facts["F050"]
    assert "平均每项任务 40.0 米" in facts["F050"]


def test_groove_mean_includes_measured_zero_and_excludes_missing(report):
    missing = day("2026-12-01", 30, None, missing_groove_length_count=2)
    result = report(missing, day("2026-12-02", 50, 0), day("2026-12-03", 60, 40))
    facts = build_context(result, result.monthly_records)["facts"]
    assert "平均每项任务 10.0 米" in next(f["value"] for f in facts if f["id"] == "F050")
    empty = report(missing)
    assert all(f["id"] != "F050" for f in build_context(empty, empty.monthly_records)["facts"])


@pytest.mark.parametrize("incomplete", [None, 0, 1])
def test_analysis_only_compares_complete_measurements(report, incomplete):
    rows = [day("2026-12-01", 100, 40), day("2026-11-01", 100, 80)]
    if incomplete is not None:
        rows[incomplete].update(missing_cut_length_count=1, missing_groove_length_count=1)
    result = report(*rows)
    context = build_context(result, result.monthly_records)
    context["scope"] = dict(report_type="leadership", ongoing=False, comparison_start="2026-11-01")
    comparison_insights(context)
    facts = {fact["id"]: fact["value"] for fact in context["facts"]}
    text = production_comparison(context["comparisons"], has_previous=True, ongoing=False)
    assert ("F048" in facts) == (incomplete != 0)
    assert ("F055" in facts) == (incomplete is None)
    assert ("两期切割长度均为" in text) == (incomplete is None)
    if incomplete is not None:
        assert "不比较切割长度" in text
        assert "100" in text
        assert any("坡口长度缺测 1 项" in line for line in context["data_quality"])
    assert "两期任务量均为" in text
