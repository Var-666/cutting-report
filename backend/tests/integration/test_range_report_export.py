from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest

from app.modules.reports.generation.common import cutting_report_identity
from tests.range_report_fixtures import _pipeline


@pytest.mark.parametrize(
    ("report_type", "expected_heading", "project_code", "expected_tasks"),
    [
        ("leadership", "区间每日明细与趋势", None, 42),
        ("workshop", "车间生产明细与趋势", "A002", 21),
        ("equipment", "区间任务能耗明细", None, 42),
    ],
)
def test_pipeline_exports_the_selected_range(state_database,
    tmp_path: Path,
    report_type: str,
    expected_heading: str,
    project_code: str | None,
    expected_tasks: int,
) -> None:
    settings, metadata, pipeline = _pipeline(state_database, tmp_path)
    now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    metadata.create_job(
        report_id="rpt_range",
        report_date="2026-08-18",
        period_start="2026-08-18",
        period_end="2026-08-20",
        project_code=project_code,
        ship_no=None,
        request_id="req_range",
        created_at=now,
        report_type=report_type,
        parameters={"chart_type": "bar_line", "source_fingerprint": cutting_report_identity(settings)},
    )

    job = metadata.claim_next_job(now)
    assert job is not None
    pipeline.run(job)

    completed = metadata.get_job("rpt_range")
    assert completed is not None
    assert completed["status"] == "completed"
    assert completed["period_start"] == "2026-08-18"
    assert completed["period_end"] == "2026-08-20"
    assert completed["task_count"] == expected_tasks
    assert "2026-08-18_至_2026-08-20" in completed["filename"]
    html = (settings.reports_dir / completed["relative_path"]).read_text(
        encoding="utf-8"
    )
    assert "2026-08-18 至 2026-08-20" in html
    assert expected_heading in html
    if report_type == "workshop":
        assert ">工人工时汇总</h2>" not in html
        assert "所选区间暂无工人确认数据" not in html


@pytest.mark.parametrize('committed', [False, True])
def test_archive_is_removed_only_after_confirmed_rollback(state_database, tmp_path, monkeypatch, committed):
    from psycopg import Transaction

    settings, metadata, pipeline = _pipeline(state_database, tmp_path)
    now = datetime.now(ZoneInfo(settings.timezone))
    metadata.create_job(report_id='archive-commit', report_type='leadership', report_date=now.date().isoformat(),
                        parameters={"source_fingerprint": cutting_report_identity(settings)},
                        project_code=None, ship_no=None, request_id='archive', created_at=now.isoformat())
    job = metadata.claim_next_job(now.isoformat())
    archive = settings.reports_dir / f'{now:%Y}/{now:%m}/archive-commit.html'
    original_exit = Transaction.__exit__
    attempts = []

    def finish(self, *args):
        if attempts or not archive.is_file():
            return original_exit(self, *args)
        attempts.append(archive.read_bytes())
        error = OSError('database commit reply lost')
        original_exit(self, *args) if committed else original_exit(self, type(error), error, None)
        raise error

    monkeypatch.setattr(Transaction, '__exit__', finish)

    def publish():
        pipeline.run(job)

    if committed:
        publish()
        assert metadata.get_job(job['report_id'])['status'] == 'completed' and archive.exists()
    else:
        with pytest.raises(OSError, match='commit reply'):
            publish()
        assert metadata.get_job(job['report_id'])['relative_path'] is None and not archive.exists()
    assert len(attempts) == 1 and '报告结束'.encode() in attempts[0]


def test_workshop_task_link_filters_real_id_within_original_period(state_database, tmp_path):
    settings, metadata, pipeline = _pipeline(state_database, tmp_path)
    _, records = pipeline.range_service.workshop_records(date(2026, 8, 18), date(2026, 8, 20))
    assert records
    from app.modules.cutting.workshop import WorkshopService
    service = WorkshopService(None, None, settings, range_report_service=pipeline.range_service)
    query = dict(start_date=date(2026, 8, 18), end_date=date(2026, 8, 20), project_name=None,
        confirmation_status='all', page=1, page_size=10, task_id=records[0].task_id)
    linked = service.list_range_tasks(**query)
    assert linked['total'] == 1
    assert linked['items'][0]['task_id'] == records[0].task_id
    assert service.list_range_tasks(**(query | {'task_id': 'not-in-scope'}))['total'] == 0
    assert service.list_range_tasks(**(query | {'start_date': date(2026, 8, 21), 'end_date': date(2026, 8, 22)}))['total'] == 0


@pytest.mark.parametrize('kind', ['leadership', 'workshop', 'equipment'])
def test_html_export_displays_dynamic_brief_and_keeps_backend_evidence(state_database, tmp_path, kind):
    from app.models.domain import AnalysisResult
    from app.modules.reports.analysis.brief_validation import validate_brief
    settings, metadata, pipeline = _pipeline(state_database, tmp_path)
    def model(report_type, context):
        candidate = context['candidates'][0]
        brief = validate_brief(dict(headline='测试数据生产简报', summary='根据本期真实统计口径解释生产记录。',
            key_metric_ids=candidate['evidence_ids'][:2], findings=[dict(candidate_id=candidate['id'], title='测试发现', detail='关联记录可供核对。',
                evidence_ids=candidate['evidence_ids'])], actions=[]), context)
        return AnalysisResult(status='success', overview=brief['summary'], features='', alerts='', suggestions='', brief=brief)
    pipeline.analysis_service.llm.analyze_context = model
    now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec='seconds')
    metadata.create_job(report_id='brief-export', report_type=kind, report_date='2026-08-18',
        period_start='2026-08-18', period_end='2026-08-20', project_code=None, ship_no=None,
        request_id='brief-export-test', created_at=now,
        parameters={'chart_type': 'bar_line', 'source_fingerprint': cutting_report_identity(settings)})
    pipeline.run(metadata.claim_next_job(now))
    saved = metadata.get_job('brief-export')
    assert saved['status'] == 'completed', saved
    html = (settings.reports_dir / saved['relative_path']).read_text()
    assert '测试数据生产简报' in html and '测试发现' in html
    assert '分析依据' not in html and '模型输入' not in html
    assert 'analysis-card overview' not in html
    assert '<h3>建议跟进</h3>' not in html
