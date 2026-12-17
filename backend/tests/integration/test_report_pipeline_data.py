from datetime import date
import pytest


from tests.report_pipeline_fixtures import report_flow as report_flow


def test_equipment_daily_and_single_day_range_share_facts_but_keep_summary_formats(report_flow, monkeypatch):
    pipeline, run, analyses = report_flow
    queries = []
    client = pipeline.query_service.repository.client
    original = client.fetch_all

    def fetch(sql, parameters):
        if len(parameters) == 7:
            queries.append((parameters[1].date(), parameters[2].date()))
        return original(sql, parameters)

    monkeypatch.setattr(client, "fetch_all", fetch)
    daily, daily_html = run("daily", "equipment", parameters={"report_month": "2024-01"})
    interval, interval_html = run("interval", "equipment", period_start="2024-02-29", period_end="2024-02-29")
    for key in ("equipment_records", "equipment_summary", "units", "energy_notice"):
        assert daily[key] == interval[key]
    assert daily["charts"]["equipment_detail"] == interval["charts"]["equipment_detail"]
    assert [row["task_id"] for row in daily["equipment_records"]] == ["4"]
    assert queries.count((date(2024, 2, 29), date(2024, 3, 1))) == 2  # one primary query per report
    assert daily["filters"]["period_start"] == daily["filters"]["period_end"] == "2024-02-29"
    assert daily["energy_month"]["report_month"] == "2024-01"
    assert len(daily["energy_month"]["rows"]) == 31
    assert len(interval["energy_month"]["rows"]) == 12
    assert interval["energy_month"]["period_start"] == "2023-03-01"
    assert interval["energy_month"]["period_end"] == "2024-02-29"
    assert "月度每日能耗汇总" in daily_html
    assert "近 12 个月月度能耗汇总" in interval_html
    assert analyses[0]["comparisons"]["comparison_date"] == "2024-02-28"
    assert analyses[0]["comparisons"]["year_ago_date"] == "2023-02-28"
    assert analyses[1]["comparisons"]["comparison_date"] == "2024-02-28"
    assert analyses[1]["comparisons"]["year_ago_date"] is None


def test_leadership_month_and_full_month_range_keep_calendar_and_comparison_semantics(report_flow):
    _, run, analyses = report_flow
    monthly, monthly_html = run("monthly", "leadership", report_date="2024-02-15")
    interval, _ = run("interval", "leadership", period_start="2024-02-01", period_end="2024-02-29")
    for report in (monthly, interval):
        assert report["meta"]["period_start"] == report["filters"]["period_start"] == "2024-02-01"
        assert report["meta"]["period_end"] == report["filters"]["period_end"] == "2024-02-29"
        assert report["leadership"]["period_start"] == "2024-02-01"
        assert report["leadership"]["period_end"] == "2024-02-29"
        assert report["leadership"]["current_month_total"]["task_count"] == 2
        assert report["leadership"]["current_month_total"]["cut_length_m"] == 2.4
        assert [row["period_start"] for row in report["leadership"]["daily_records"]] == ["2024-02-29", "2024-02-01"]
    assert monthly["leadership"]["monthly_records"] == interval["leadership"]["monthly_records"]
    assert len(monthly["leadership"]["monthly_records"]) == 12
    assert "当月明细与趋势" in monthly_html
    monthly_context, range_context = analyses
    assert monthly_context['report_month'] == '2024-02'
    assert monthly_context['comparisons']['comparison_date'] == '2024-01-01 至 2024-01-31'
    assert monthly_context['comparisons']['task_yoy_percent'] == 100.0
    assert range_context['comparisons']['comparison_date'] == '2024-01-03 至 2024-01-31'


@pytest.mark.parametrize(("selected", "last_day"), [
    ("2023-02-15", "2023-02-28"), ("2024-02-15", "2024-02-29"),
    ("2024-04-15", "2024-04-30"), ("2024-12-15", "2024-12-31"),
])
def test_legacy_leadership_month_has_one_consistent_calendar_period(report_flow, selected, last_day):
    _, run, _ = report_flow
    report, _ = run("calendar", "leadership", report_date=selected)
    first_day = selected[:8] + "01"
    for section in ("meta", "filters", "leadership"):
        assert report[section]["period_start"] == first_day
        assert report[section]["period_end"] == last_day


def test_invalid_legacy_equipment_month_is_rejected_before_source_queries(report_flow, monkeypatch):
    pipeline, run, _ = report_flow

    def unexpected_query(*args, **kwargs):
        pytest.fail("An invalid summary month must not start external queries")

    monkeypatch.setattr(pipeline.query_service.repository.client, "fetch_all", unexpected_query)
    with pytest.raises(ValueError, match="导出月份无效"):
        run("invalid-month", "equipment", parameters={"report_month": "2024-13"})
    assert list(pipeline.settings.reports_dir.rglob("*.html")) == []


@pytest.mark.parametrize("interval", [False, True])
def test_required_equipment_summary_failure_prevents_both_formats_from_publishing(report_flow, monkeypatch, interval):
    pipeline, run, _ = report_flow

    client = pipeline.query_service.repository.client
    original = client.fetch_all

    def failed_summary(sql, parameters):
        if len(parameters) == 3 and type(parameters[1]) is date:
            raise OSError("summary unavailable")
        return original(sql, parameters)

    monkeypatch.setattr(client, "fetch_all", failed_summary)
    period = {"period_start": "2024-02-29", "period_end": "2024-02-29"} if interval else {}
    with pytest.raises(OSError, match="summary unavailable"):
        run("failed-summary", "equipment", **period)
    assert pipeline.metadata.get_job("failed-summary")["status"] != "completed"
    assert list(pipeline.settings.reports_dir.rglob("*.html")) == []
