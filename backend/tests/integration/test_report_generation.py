"""Protect deterministic report payloads and task transitions across P03."""
from app.database.postgres import PostgresDatabase
from datetime import date

import pytest

from app.modules.reports.analysis.common import generate_data_version
from app.models.domain import ReportFilter
from app.modules.reports.generation.workshop import prepare_report
from tests.analysis_fakes import model_analysis
from tests.report_pipeline_fixtures import pipeline_job, rendered_reports


EXPECTED_REPORTS = {('leadership', False): 'aebde5a1165b21a18401b4d67fe21c96ea4470b53ccdf55ccb83aa0c1e1d031d',
 ('leadership', True): '4c12649bb3291777d11e2246671a847620ded5b84550494f094a0acd3c5c3ed7',
 ('workshop', False): '9662574de5a01189400f8731d25c502d1e4fae59eebebc1b3885498f170ed6bb',
 ('workshop', True): '6d7624f744d91466378c26c1eca955bd2ae44540a72c9fb3cc1f6b1cd1a48179',
 ('equipment', False): '56d1523a0a492d856eef552a59e94bf02cbdd58f4c4cf10e03fb091b31dc6f8d',
 ('equipment', True): 'ead5f38215683bc062b492f67ab387c24f5a4d35b77db1b7bfe5be989196957a'}


def business_payload(value):
    if isinstance(value, dict):
        return {key: business_payload(item) for key, item in value.items()
                if key not in {'generated_at', 'data_updated_at', 'data_as_of', 'query_duration_ms', 'system_version'}}
    if isinstance(value, list):
        return [business_payload(item) for item in value]
    return value


@pytest.mark.parametrize(('report_type', 'interval'), EXPECTED_REPORTS)
def test_report_payload_and_transitions_are_unchanged(state_database, postgres_state, tmp_path, report_type, interval):
    pipeline, job = pipeline_job(state_database, tmp_path, report_type, interval)
    pipeline.analysis_service.llm.analyze_context = model_analysis
    captured = rendered_reports(pipeline)
    with PostgresDatabase(postgres_state[2]) as owner:
        with owner.connect() as connection:
            connection.execute("""
                CREATE TABLE report_transitions (
                    id bigint GENERATED ALWAYS AS IDENTITY, status text, message text, ai_status text);
                GRANT INSERT ON report_transitions TO cutting_app;
                CREATE FUNCTION record_transition() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    INSERT INTO report_transitions (status, message, ai_status)
                    VALUES (NEW.status, NEW.stage_message, NEW.ai_status);
                    RETURN NEW;
                END $$;
                CREATE TRIGGER record_transition AFTER UPDATE OF status ON report_jobs
                FOR EACH ROW WHEN (NEW.status <> 'completed') EXECUTE FUNCTION record_transition()
            """, prepare=False)
        # The report's closure windows are anchored to the job submission time.
        pipeline.run({**job, 'created_at': '2026-09-10T10:00:00+08:00'})
        with owner.connect() as connection:
            transitions = [
                (row['status'], row['message'], {'ai_status': row['ai_status']} if row['status'] == 'rendering' else {})
                for row in connection.execute('SELECT * FROM report_transitions ORDER BY id')
            ]
    completed = pipeline.metadata.get_job(job['report_id'])
    assert completed['status'] == 'completed'
    assert (pipeline.settings.reports_dir / completed['relative_path']).is_file()
    actual = generate_data_version(business_payload({
        'report': captured[0], 'transitions': transitions,
        'task_count': completed['task_count'], 'ai_status': completed['ai_status'],
    }))
    assert actual == EXPECTED_REPORTS[(report_type, interval)]


def test_persisted_job_without_template_compares_raw_equipment_counts_on_calendar_dates(state_database, tmp_path):
    pipeline, job = pipeline_job(state_database, tmp_path, 'custom', False)
    model_inputs = []

    def model(kind, context):
        model_inputs.append((kind, context))
        return model_analysis(kind, context)

    pipeline.analysis_service.llm.analyze_context = model
    job = {**job, 'report_date': '2024-02-29', 'created_at': '2024-02-29T18:00:00+08:00'}
    prepared = prepare_report(
        job, 'custom', settings=pipeline.settings, workshop_repository=pipeline.workshop_repository,
        range_service=pipeline.range_service, query_service=pipeline.query_service,
        statistics_service=pipeline.statistics_service, chart_service=pipeline.chart_service,
        analysis_service=pipeline.analysis_service, ensure_active=lambda: None,
        update_status=lambda *_: None, analyze=lambda run, **_: run(),
    )
    (kind, context), = model_inputs
    assert kind == 'equipment' and context['report_date'] == '2024-02-29'
    assert context['energy_data_mode'] == 'unavailable' and context['energy_notice'] == ''
    assert prepared.analysis_status == 'success'
    trend = next(fact['source'] for fact in prepared.report['analysis']['facts'] if fact['id'] == 'F005')
    for day in (date(2024, 2, 28), date(2023, 2, 28)):
        records = pipeline.query_service.fetch_report_data(ReportFilter(report_date=day)).equipment_records
        assert records and f'{day.isoformat()} {len(records)} 项' in trend
