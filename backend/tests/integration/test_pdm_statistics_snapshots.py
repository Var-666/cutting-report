from tests.runtime_factories import make_database_services
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from app.database.coordination import CoordinationRepository
from app.modules.reports.snapshot_repository import ReportSnapshotRepository
from app.models.pdm_statistics import PdmOptionsQuery, PdmStatisticsQuery
from app.modules.pdm.statistics import PdmStatisticsService, PDM_STATISTICS_SCOPE
from app.modules.reports.provider import report_provider, report_providers
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshFailed
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings


class Source:
    def __init__(self):
        self.calls = Counter()

    def summary(self, kind, filters, query):
        self.calls['summary'] += 1
        return []

    def overview(self, kind):
        self.calls['overview'] += 1
        return [{'total': 4, 'completed': 2, 'on_time': 1}]

    def options(self, kind, filters):
        self.calls['options'] += 1
        return [{'field': 'projects', 'value': 'p1', 'label': '项目一'}]

    def project_options(self):
        self.calls['projects'] += 1
        return [{'value': 'p1', 'label': '项目一'}, {'value': 'p2', 'label': '项目二'}, {'value': 'p3', 'label': '无文档项目'}]

    def option_records(self, kind):
        self.calls['option_records'] += 1
        return [dict(type_name=name, projects=project, professions=profession, profession_label=label,
                     responsible_people=person, levels='A', areas=area, manufactory='是')
                for name, project, profession, label, person, area in [
                    ('设备审批表', 'p1', 'f1', '船体', '甲', '机舱'),
                    ('设备审批表', 'p1', 'f2', '轮机', '乙', '甲板'),
                    ('设备认可资料', 'p2', 'f1', '船体', '', '机舱'),
                ]]


@pytest.fixture
def configured(tmp_path, postgres_state):
    cfg = state_settings(configuration(tmp_path), postgres_state)
    source = Source()
    snapshots = ReportSnapshotRepository(postgres_state[0])
    queue = CoordinationRepository(postgres_state[0])
    service = PdmStatisticsService(source, settings=cfg, snapshots=snapshots, coordination=queue, source_identity='pdm-source')
    return cfg, source, snapshots, queue, service


def finish(queue, service):
    owner = queue.acquire('worker:test-pdm', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    assert task['device_id'] == PDM_STATISTICS_SCOPE
    service.refresh_summary(task['payload']['report_type'], task['payload']['query'], requested_at=task['created_at'])
    queue.finish_task(task, owner)
    queue.release('worker:test-pdm', owner)


def test_pdm_cold_queries_deduplicate_and_restart_reuses_source_isolated_snapshots(configured, monkeypatch):
    cfg, source, snapshots, queue, service = configured
    requests = []
    request_refresh = queue.request_snapshot_refresh
    def enqueue(*args, **kwargs):
        requests.append(1)
        return request_refresh(*args, **kwargs)
    monkeypatch.setattr(queue, 'request_snapshot_refresh', enqueue)
    for _ in range(3):
        with pytest.raises(SnapshotRefreshBusy):
            service.overview()
    assert not source.calls
    assert queue.task_counts() == {'pending': 1}
    assert len(requests) == 1, 'preparation polls only inspect the already queued task'
    finish(queue, service)
    first = service.overview()
    assert first.equipment.total == 4 and first.drawing.total == 4
    assert first.meta.report_data.refreshing is False
    restarted = PdmStatisticsService(source, settings=cfg, snapshots=snapshots, coordination=queue, source_identity='pdm-source')
    assert restarted.overview().meta.report_data.data_as_of == first.meta.report_data.data_as_of
    assert source.calls == {'overview': 2}
    changed = PdmStatisticsService(source, settings=cfg, snapshots=snapshots, coordination=queue, source_identity='new-source')
    with pytest.raises(SnapshotRefreshBusy):
        changed.overview()
    assert source.calls == {'overview': 2}


def test_pdm_report_multiselect_order_shares_key_but_empty_people_remain_distinct(configured):
    _, source, _, queue, service = configured
    values = dict(document_kinds=['equipment'], start_date=date(2026, 11, 1), end_date=date(2026, 11, 30),
                  equipment={'projects': ['p2', 'p1']})
    query = PdmStatisticsQuery(**values)
    with pytest.raises(SnapshotRefreshBusy):
        service.report(query)
    finish(queue, service)
    reverse = PdmStatisticsQuery(**{**values, 'equipment': {'projects': ['p1', 'p2']}})
    report = service.report(reverse)
    assert len(report.tables) == 3
    assert report.summaries.equipment.total_rate is None
    assert source.calls == {'summary': 1}
    empty_people = reverse.model_copy(update={'equipment': reverse.equipment.model_copy(update={'responsible_people': []})})
    with pytest.raises(SnapshotRefreshBusy):
        service.report(empty_people)


def test_new_option_combinations_share_one_dictionary_and_do_not_query_the_source(configured):
    cfg, source, snapshots, queue, service = configured
    first = PdmOptionsQuery(kind='equipment', filters={'projects': ['p1'], 'professions': ['f1']})
    second = PdmOptionsQuery(kind='equipment', filters={'projects': ['p2'], 'professions': ['f2']})
    for query in (first, second):
        with pytest.raises(SnapshotRefreshBusy):
            service.options(query)
    assert queue.task_counts() == {'pending': 1}
    assert not source.calls
    finish(queue, service)
    result = service.options(first)
    assert [item.value for item in result.projects] == ['p1', 'p2', 'p3']
    assert {item.value for item in result.professions} == {'f1', 'f2'}
    assert [item.value for item in result.responsible_people] == ['甲']
    assert [item.value for item in result.areas] == ['机舱']
    assert service.options(second).responsible_people == []
    other = service.options(PdmOptionsQuery(kind='equipment', filters={'types': ['设备认可资料'], 'projects': ['p2']}))
    assert [(item.value, item.label) for item in other.responsible_people] == [('', '未填写')]
    assert service.options(PdmOptionsQuery(kind='equipment', filters={'projects': ['p3']})).professions == []
    assert queue.task_counts().get('pending', 0) == 0
    assert source.calls == {'projects': 1, 'option_records': 1}
    restarted = PdmStatisticsService(source, settings=cfg, snapshots=snapshots, coordination=queue, source_identity='pdm-source')
    assert restarted.options(first).model_dump() == result.model_dump()
    assert source.calls == {'projects': 1, 'option_records': 1}


def test_option_dictionary_refresh_and_source_identity_remain_shared_and_isolated(configured):
    cfg, source, snapshots, queue, service = configured
    query = PdmOptionsQuery(kind='equipment')
    with pytest.raises(SnapshotRefreshBusy):
        service.options(query)
    finish(queue, service)
    original = service.options(query)
    refreshing = service.options(query, force=True)
    assert refreshing.meta.report_data.refreshing is True
    assert refreshing.meta.report_data.data_as_of == original.meta.report_data.data_as_of
    assert queue.task_counts() == {'pending': 1}
    records = source.option_records
    def changed(kind):
        result = records(kind)
        result[0]['responsible_people'] = '丁'
        return result
    source.option_records = changed
    finish(queue, service)
    assert source.calls == {'projects': 2, 'option_records': 2}
    refreshed = service.options(query)
    assert refreshed.meta.report_data.refreshing is False
    assert {item.value for item in refreshed.responsible_people} == {'丁', '乙', ''}
    changed = PdmStatisticsService(source, settings=cfg, snapshots=snapshots, coordination=queue, source_identity='new-source')
    with pytest.raises(SnapshotRefreshBusy):
        changed.options(query)
    assert source.calls == {'projects': 2, 'option_records': 2}
    with pytest.raises(SnapshotRefreshBusy):
        service.options(PdmOptionsQuery(kind='drawing'))
    assert queue.task_counts().get('pending') == 2


def test_pdm_expired_snapshot_keeps_real_timestamp_and_queues_one_refresh(configured):
    _, source, snapshots, queue, service = configured
    with pytest.raises(SnapshotRefreshBusy):
        service.overview()
    finish(queue, service)
    key = service._snapshot_key('overview', {})
    original = snapshots.get(key)
    old = datetime.now(timezone.utc) - timedelta(seconds=700)
    snapshots.save(replace(original, data_as_of=old, refreshed_at=old, expires_at=old + timedelta(seconds=600)))
    service.snapshot_service.revision.publish()
    for _ in range(3):
        result = service.overview()
        assert result.meta.report_data.stale and result.meta.report_data.refreshing
        assert result.meta.report_data.data_as_of == old.isoformat()
    assert queue.task_counts() == {'pending': 1}
    assert source.calls == {'overview': 2}


def test_shared_provider_lookup_does_not_require_a_production_line(configured):
    _, _, _, _, service = configured
    context = make_database_services(lines={}, shared_reports={PDM_STATISTICS_SCOPE: service})
    assert report_provider(context, PDM_STATISTICS_SCOPE) is service
    assert list(report_providers(context)) == [(PDM_STATISTICS_SCOPE, service)]
    plan = service.refresh_plan()
    assert [payload['report_type'] for payload, _ in plan] == ['overview', 'report', 'options', 'options']
    assert [payload['query']['payload']['kind'] for payload, _ in plan[2:]] == ['equipment', 'drawing']
    assert plan[1][0]['query']['payload']['date_basis'] == 'actual'
    assert plan[1][0]['query']['aggregation_version'] == 2
    assert all(interval == 300 for _, interval in plan)


def test_cold_source_waits_for_retry_and_stops_on_terminal_failure(configured, monkeypatch):
    _, _, _, queue, service = configured
    with pytest.raises(SnapshotRefreshBusy):
        service.overview()
    owner = queue.acquire('worker:test-pdm', ttl=30)
    task = queue.claim_task(owner, analysis=False)
    queue.finish_task(task, owner, 'SourceUnavailable')
    for _ in range(2):
        with pytest.raises(SnapshotRefreshBusy):
            service.overview()
    assert queue.task_counts() == {'deferred': 1}
    from app.database import coordination
    current = coordination.time()
    monkeypatch.setattr(coordination, 'time', lambda: current + 31)
    assert queue.renew('worker:test-pdm', owner, ttl=120)
    queue.admit_deferred()
    retry = queue.claim_task(owner, analysis=False)
    assert retry['task_id'] == task['task_id'] and retry['attempts'] == 2
    queue.finish_task(retry, owner, 'SOURCE_UNVERIFIED')
    with pytest.raises(SnapshotRefreshFailed):
        service.overview()
    with pytest.raises(SnapshotRefreshBusy):
        service.overview(force=True)
    queue.admit_deferred()
    retry = queue.claim_task(owner, analysis=False)
    assert retry['attempts'] == 1
    service.refresh_summary(retry['payload']['report_type'], retry['payload']['query'], requested_at=retry['created_at'])
    queue.finish_task(retry, owner)
    assert service.overview().equipment.total == 4


def test_runtime_owned_pdm_uses_consumer_scope_and_rejects_old_sources(tmp_path, postgres_state):
    from app.database.source_registry import DatabaseSourceRegistry, source_configs_json
    from app.models.database_sources import DatabaseSourceConfig
    from tests.verified_role_fixtures import build_domain_runtime
    from tests.verified_role_fixtures import current_services
    from app.worker import WorkerProcess, TaskSourceUnavailable
    cfg = configuration(tmp_path)
    sources = DatabaseSourceRegistry.from_json(cfg.database_sources_json).configs()
    sources.append(DatabaseSourceConfig(id='pdm', name='PDM', engine='sqlserver', enabled=True,
        host='pdm.test', port=1433, database='pdm', username='reader', password='test-only'))
    cfg = state_settings(replace(cfg, file_database_enabled=True, file_source_key='pdm',
        database_sources_json=source_configs_json(sources)), postgres_state)
    runtime = build_domain_runtime(cfg, role='worker')
    process = WorkerProcess(cfg, runtime)
    queue = runtime.coordination
    process.owner = queue.acquire(process.lease_name, ttl=30)
    try:
        context = current_services(runtime)
        service = report_provider(context, PDM_STATISTICS_SCOPE)
        service.repository = Source()
        with pytest.raises(SnapshotRefreshBusy):
            service.overview()
        task = queue.claim_task(process.owner, analysis=False)
        assert task['device_id'] == PDM_STATISTICS_SCOPE
        with process.scope():
            with process.runtime.configuration_runtime.operation():
                process._handle(task)
            queue.finish_task(task, process.owner)
        assert service.overview().equipment.total == 4
        assert service.repository.calls == {'overview': 2}
        with pytest.raises(TaskSourceUnavailable):
            with process.runtime.configuration_runtime.operation():
                process._handle({**task, 'payload': {**task['payload'], 'source_fingerprint': 'retired'}})
        runtime.configuration_writer.repository.update({'file_database_enabled': False}, updated_by='fixture')
        with process.runtime.configuration_runtime.operation():
            process._handle(task)
        assert service.repository.calls == {'overview': 2}
    finally:
        process.stop()
