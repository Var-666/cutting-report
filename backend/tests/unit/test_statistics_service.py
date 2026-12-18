from datetime import datetime
from decimal import Decimal
from functools import partial

from app.models.domain import SummaryBaseRecord, WorkshopRecord
from app.modules.cutting.statistics import (
    StatisticsService,
    build_top_cut_length_tasks,
    build_worker_work_summaries,
    build_workshop_task_distributions,
)


def record(
    task_id: str,
    cut: str | None,
    groove: str | None,
    work: str | None,
) -> SummaryBaseRecord:
    return SummaryBaseRecord(
        task_id=task_id,
        project_code="A001",
        ship_no="S001",
        segment_name="P01",
        program_no=f"OP-{task_id}",
        cut_length=Decimal(cut) if cut is not None else None,
        groove_length=Decimal(groove) if groove is not None else None,
        work_time=Decimal(work) if work is not None else None,
    )


def test_calculate_core_metrics_and_null_rules() -> None:
    result = StatisticsService().calculate(
        [
            record("1", "100", "20", "10"),
            record("2", "200", None, "30"),
            record("3", None, "40", None),
        ]
    )

    assert result.summary.task_count == 3
    assert result.summary.total_cut_length == Decimal("300")
    assert result.summary.total_groove_length == Decimal("60")
    assert result.summary.total_work_time == Decimal("40")
    assert result.summary.avg_cut_length == Decimal("150")
    assert result.summary.avg_groove_length == Decimal("30")
    assert result.summary.avg_work_time == Decimal("20")
    assert result.summary.min_cut_length == Decimal("100")
    assert result.summary.max_cut_length == Decimal("200")


def test_duplicate_task_is_not_counted_twice() -> None:
    result = StatisticsService().calculate(
        [record("1", "100", "20", "10"), record("1", "999", "999", "999")]
    )

    assert result.summary.task_count == 1
    assert result.summary.total_cut_length == Decimal("100")
    assert any("重复任务" in item.message for item in result.data_quality)


def test_missing_length_keeps_task_and_other_measurements() -> None:
    result = StatisticsService().calculate([record("1", None, "20", "10")])

    assert result.summary.task_count == 1
    assert result.summary.avg_cut_length is None
    assert result.summary.total_groove_length == Decimal("20")
    assert result.summary.total_work_time == Decimal("10")
    assert any("切割长度缺失" in item.message for item in result.data_quality)


def workshop_record(
    task_id: str,
    work: str | None = None,
    worker_id: str | None = None,
    worker_name: str | None = None,
    company_no: str | None = None,
    confirmed_at: str | None = None,
    *,
    cut: str | None = None,
    groove: str | None = None,
) -> WorkshopRecord:
    return WorkshopRecord(
        task_id=task_id,
        project_code="A001",
        ship_no="S001",
        segment_name="P01",
        program_no=f"OP-{task_id}",
        cut_length=Decimal(cut) if cut is not None else None,
        groove_length=Decimal(groove) if groove is not None else None,
        work_time=Decimal(work) if work is not None else None,
        confirmed_by_id=worker_id,
        confirmed_by=worker_name,
        confirmed_by_company_no=company_no,
        confirmed_at=datetime.fromisoformat(confirmed_at) if confirmed_at else None,
    )


def test_worker_work_summary_uses_only_confirmed_tasks_and_company_numbers() -> None:
    task = partial(workshop_record, cut="10.5", groove="2.5")
    summaries = build_worker_work_summaries(
        [
            task("1", "60", "worker-a", "张三", "C001", "2026-09-01T09:00:00+08:00"),
            task("2", "120", "worker-a", "张三", "C001", "2026-09-02T10:00:00+08:00"),
            task("3", "60", "worker-b", "李四", "C002", "2026-09-02T09:00:00+08:00"),
            task("4", "999"),
        ]
    )

    assert [item["company_no"] for item in summaries] == ["C001", "C002"]
    assert summaries[0]["confirmed_task_count"] == 2
    assert summaries[0]["total_cut_length"] == Decimal("21.0")
    assert summaries[0]["total_work_time_seconds"] == Decimal("180")
    assert summaries[0]["work_time_share"] == 75.0
    assert summaries[0]["last_confirmed_at"] == datetime.fromisoformat(
        "2026-09-02T10:00:00+08:00"
    )


def test_workshop_task_distributions_use_complete_real_records() -> None:
    task = partial(workshop_record, cut="10", groove="0")
    records = [
        task("1", "30", worker_name="张三"),
        task("2", "120"),
        task("3", "600", worker_name="李四"),
        task("4", "2400"),
        task("5"),
    ]

    result = build_workshop_task_distributions(records)

    assert [item["count"] for item in result["duration_distribution"]] == [1, 1, 1, 1, 1]
    assert result["duration_distribution"][-1]["label"] == "暂无时长"
    assert result["status_distribution"] == [
        {"key": "confirmed", "label": "已确认", "count": 2},
        {"key": "pending", "label": "待确认", "count": 3},
    ]


def test_top_cut_length_tasks_skips_missing_lengths_and_keeps_a_stable_top_five() -> None:
    records = [workshop_record(str(index), cut=str(index)) for index in range(1, 7)]
    records.extend([workshop_record("missing", cut=None), workshop_record("negative", cut="-1"), workshop_record("zero", cut="0")])
    records.append(workshop_record("0", cut="6"))

    ranked = build_top_cut_length_tasks(records)

    assert [row["task_id"] for row in ranked] == ["0", "6", "5", "4", "3"]
    assert ranked[0]["cut_length_m"] == Decimal("6")
    assert build_top_cut_length_tasks([workshop_record("missing", cut=None), workshop_record("zero", cut="0")]) == []
