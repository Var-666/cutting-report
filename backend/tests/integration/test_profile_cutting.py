from dataclasses import replace
from datetime import date, datetime
import json
import sqlite3
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.api.auth import optional_user
from app.database.source_registry import DatabaseSourceRegistry
from app.database.sqlserver import SqlServerClient
from app.device_config import ProductionLineInstance
from app.modules.profile_cutting.runtime import build_profile_cutting_line
from app.modules.profile_cutting import service as profile_service
from app.modules.reports.analysis import llm
from app.modules.reports.provider import report_providers
from app.modules.reports.snapshot_repository import ReportKey, ReportSnapshot, fingerprint
from tests.web_fixtures import database_services, replace_database_services


class MemorySnapshots:
    def __init__(self):
        self.records = {}

    def get(self, key: ReportKey):
        return self.records.get(key.values)

    def save(self, snapshot: ReportSnapshot):
        self.records[snapshot.key.values] = snapshot


class PendingRefresh:
    def __init__(self):
        self.enqueued = []
        self.statuses = {}

    def snapshot_refresh_status(self, line_id, payload):
        return self.statuses.get(fingerprint((line_id, payload)), (False, False))

    def request_snapshot_refresh(self, line_id, payload, *, retry_failed=False):
        self.enqueued.append((line_id, payload))
        self.set_status(line_id, payload, True, False)

    def set_status(self, line_id, payload, refreshing, failed):
        self.statuses[fingerprint((line_id, payload))] = (refreshing, failed)


def test_profile_cutting_counts_first_completion_and_excludes_only_conflicting_metrics(shared_web, state_database, monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 4, 23, 59, 59, tzinfo=ZoneInfo('Asia/Shanghai')).astimezone(tz)

    monkeypatch.setattr(profile_service, 'datetime', FixedClock)
    context = database_services(shared_web)
    line = ProductionLineInstance(id='profile', name='型材切割', type='profile_cutting',
                                  source_key='profile-db')
    catalog = context.catalog.model_copy(update={'lines': (*context.catalog.lines, line)})
    source = context.database_sources.get('cutting-production').model_copy(
        update={'id': line.source_key, 'database': 'sc_ODS_xingcai', 'enabled': True},
    )
    sources = DatabaseSourceRegistry((*context.database_sources.configs(), source), capacity=context.database_sources.capacity)
    sources.validate_lines(catalog, demo=True)
    settings = replace(context.settings, llm_enabled=True, llm_model='fixture',
                       llm_base_url='http://model.test/v1', llm_api_key='fixture-key')
    runtime = build_profile_cutting_line(settings, line, sources, None, None,
                                         database=state_database, report_snapshots=MemorySnapshots(),
                                         coordination=None)
    replace_database_services(shared_web, catalog=catalog, database_sources=sources, lines={line.id: runtime})
    assert list(report_providers(database_services(shared_web))) == [(line.id, runtime.service)]

    with sqlite3.connect(':memory:', check_same_thread=False) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ':memory:' AS dbo")
        db.execute('CREATE TABLE dbo.record001 (devicenumber, stime, KeyCode3, RawCondition, RawPartCount, RawHoleCount, CutLength, '
                   'KeyCode1, KeyCode4, KeyCode5, KeyCode6)')
        ship = ('H-01', '样例船', 'B02')
        db.executemany('INSERT INTO dbo.record001 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [
            (2, '2026-12-03 23:59:58', 'old-lot', 2, 4, 1, 250, '历史任务', *ship),
            (1, '2026-12-04 00:00:02', 'old-lot', 2, 4, 1, 250, '历史任务', *ship),
            (1, '2026-12-04 02:10:00', 'good-lot', 1, 99, 99, 999, '  左端切割 ', *ship),
            (1, '2026-12-04 02:11:00', 'good-lot', 2, 3, 0, 900, '右端切割', *ship),
            (1, '2026-12-04 02:12:00', 'good-lot', 2, 3, 0, 900, '左端切割', *ship),
            (1, '2026-12-04 23:59:59', 'review-lot', 2, 7, 2, 1100, '   ', 'H-02', None, 'C01'),
            (None, '2026-12-05 00:00:00', 'review-lot', 2, 8, 2, 1100, None, 'H-02', None, 'D01'),
            (1, '2026-12-05 00:00:01', 'review-lot', 1, 8, 2, 1100, None, 'H-02', None, 'C01'),
            (1, '2026-12-04 10:00:00', '   ', 2, 9, 9, 99, '空标识任务', *ship),
            (2, '2026-12-04 01:00:00', 'other-device', 2, 1, 1, 1000, '打孔', *ship),
        ])

        for column in ('etime', 'EquipmentState', 'KeyCode2', 'WorkpieceCondition', 'Dou11'):
            db.execute(f'ALTER TABLE dbo.record001 ADD COLUMN {column}')
        empty_activity = dict(observed_seconds=0, expected_seconds=2 * 86399, coverage=0,
                              unidentified_samples=0, recovered_parts=0, completed_parts=0, abnormal_parts=0, unfinished_parts=0, part_length_m=0,
                              running=0, idle=0, paused=0, alarm=0, stopped=0, powered=0, utilization=None)
        reads = []

        def fetch(client, sql, parameters):
            assert client.source == line.source_key
            reads.append(parameters)
            values = tuple(value.isoformat() if isinstance(value, date) else value for value in parameters)
            return [dict(row) for row in db.execute(sql, values)]

        monkeypatch.setattr(SqlServerClient, 'fetch_all', fetch)
        role = None
        monkeypatch.setitem(shared_web.dependency_overrides, optional_user, lambda: {'role': role} if role else None)
        client = TestClient(shared_web)
        url = '/api/v1/profile-cutting/report'
        params = {'start': '2026-12-04', 'end': '2026-12-04', 'page_size': 1}
        headers = {'X-Production-Line': line.id}
        assert client.get(url, params=params, headers=headers).status_code == 401
        role = 'worker'
        assert client.get(url, params=params, headers=headers).status_code == 403
        role = 'admin'
        assert client.get(url, params=params).status_code == 422
        assert client.get(url, params=params, headers={'X-Production-Line': 'Cutter01'}).status_code == 403
        response = client.get(url, params=params, headers=headers)
        assert response.status_code == 200, response.text
        first = response.json()['data']
        assert first['summary'] == dict(activity=empty_activity, lot_count=3, part_count=4, cut_length_m=3.0, hole_count=3, review_count=1)
        assert first['total'] == 3
        assert first['items'] == [dict(lot_no='review-lot', started_at=None, completed_at='2026-12-04T23:59:59',
                                       task_names=[], ship_no='H-02', ship_name=None, section_no=None,
                                       part_count=None, cut_length_m=1.1, hole_count=2, needs_review=True)]
        initial_reads = len(reads)
        second = client.get(url, params={**params, 'page': 2}, headers=headers).json()['data']
        assert [lot['lot_no'] for lot in second['items']] == ['good-lot']
        assert second['items'][0]['started_at'] == '2026-12-04T02:10:00'
        assert second['items'][0]['completed_at'] == '2026-12-04T02:11:00'
        assert second['items'][0]['task_names'] == ['右端切割', '左端切割']
        assert tuple(second['items'][0][key] for key in ('ship_no', 'ship_name', 'section_no')) == ship
        third = client.get(url, params={**params, 'page': 3}, headers=headers).json()['data']
        assert [lot['lot_no'] for lot in third['items']] == ['other-device']
        assert first['meta']['report_data']['source'] == 'database'
        assert second['meta']['report_data']['source'] in ('cache', 'snapshot')
        assert len(reads) == initial_reads
        assert second['summary'] == first['summary']
        assert second['data_version'] == first['data_version']
        assert first['granularity'] == 'hour'
        assert [bucket for bucket in first['trend'] if bucket['lot_count']] == [
            dict(activity=dict(empty_activity, expected_seconds=2 * 3600), period='2026-12-04T01:00:00', lot_count=1, part_count=1, cut_length_m=1.0, hole_count=1, review_count=0),
            dict(activity=dict(empty_activity, expected_seconds=2 * 3600), period='2026-12-04T02:00:00', lot_count=1, part_count=3, cut_length_m=0.9, hole_count=0, review_count=0),
            dict(activity=dict(empty_activity, expected_seconds=2 * 3599), period='2026-12-04T23:00:00', lot_count=1, part_count=None, cut_length_m=1.1, hole_count=2, review_count=1),
        ]
        next_day = client.get(url, params={'start': '2026-12-05', 'end': '2026-12-05'}, headers=headers).json()['data']
        assert next_day['items'] == []
        assert next_day['summary']['lot_count'] == 0
        combined = client.get(url, params={**params, 'start': '2026-12-03'}, headers=headers).json()['data']
        assert combined['granularity'] == 'day'
        assert [bucket['lot_count'] for bucket in combined['trend']] == [1, 3]

        analysis = runtime.service.analysis
        calls = []

        def model_reply(*_args, payload, scene, **_kwargs):
            assert scene == 'profile_cutting'
            model_input = json.loads(payload['messages'][1]['content'])
            assert all(value not in str(model_input) for value in
                       ('good-lot', 'review-lot', 'old-lot', 'other-device', '左端切割', '右端切割', '样例船', 'H-01'))
            assert model_input['scope']['period_start'] == '2026-12-04'
            assert [row['period'] for row in model_input['tables'][0]['rows']] == ['01:00', '02:00', '23:00']
            if calls:
                assert '分析包含报表中未列出的完工时段' in payload['messages'][-1]['content']
            calls.append(model_input)
            content = {
                'headline': '23:00 时段有完工记录' if len(calls) > 1 else '04：00 时段有完工记录',
                'summary': '本期完工原料为{{F001}}。',
                'key_metric_ids': [],
                'findings': [{'candidate_id': 'C_quality', 'title': '完工套料待核对', 'detail': '{{F020}}。'},
                             {'candidate_id': 'C_production', 'title': '完工时段并列', 'detail': '{{F006}}。'}],
                'actions': [{'candidate_id': 'C_quality', 'title': '核对套料记录', 'detail': '对照当班完工清单核对异常指标。'}],
            }
            return {'choices': [{'message': {'content': json.dumps(content, ensure_ascii=False)}}]}

        monkeypatch.setattr(llm, 'request_llm_json', model_reply)
        analysis_url = '/api/v1/profile-cutting/analysis'
        payload = {'start': first['start'], 'end': first['end'], 'data_version': first['data_version']}
        with monkeypatch.context() as patch:
            patch.setattr(analysis, 'settings', replace(analysis.settings, llm_api_key=''))
            result = client.get(url, params=params, headers=headers).json()['data']
            reason = '智能分析模型配置不完整，请核对接口地址、模型 ID 和密钥'
            assert not result['analysis_enabled'] and result['analysis_unavailable_reason'] == reason
            unavailable = client.post(analysis_url, json=payload, headers=headers)
            assert unavailable.status_code == 503 and unavailable.json()['detail'] == reason
            assert not calls
        assert client.post(analysis_url, json={**payload, 'data_version': '0' * 64}, headers=headers).status_code == 409
        response = client.post(analysis_url, json=payload, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()['data']
        assert result['display']['profile_id'] == 'profile_cutting'
        assert result['display']['metric_cards'][0]['value'] == 3
        assert result['display']['findings'][0]['candidate_id'] == 'C_quality'
        assert result['brief']['headline'] == '23:00 时段有完工记录'
        assert result['brief']['summary'] == '本期完工原料为3 份。'
        assert result['brief']['findings'][0]['evidence_ids'] == ['F020']
        assert result['brief']['findings'][1]['detail'] == '01:00 等 3 个时段并列，每个时段完工 1 份。'
        assert result['data_version'] == first['data_version']
        assert client.post(analysis_url, json=payload, headers=headers).json()['data']['cached'] is True
        assert len(calls) == 2

        queue = PendingRefresh()
        runtime.service.snapshots.coordination = queue
        monthly_url = '/api/v1/profile-cutting/monthly'
        cold = client.get(monthly_url, headers=headers)
        assert cold.status_code == 503
        assert cold.headers['X-Report-Error'] == 'snapshot_refresh_busy'
        (_, history), (_, current) = queue.enqueued
        assert history['report_type'] == current['report_type'] == 'profile-cutting:monthly'
        assert history['query'] == {'start': '2026-01-01', 'end': '2026-11-30'}
        assert current['query'] == {'start': '2026-12-01', 'end': '2026-12-04'}
        plan = runtime.service.refresh_plan()
        day, current_plan, history_plan = plan
        assert day[0]['query'] == {'start': '2026-12-04', 'end': '2026-12-04'}
        assert current_plan == (current, settings.report_background_refresh_seconds)
        assert history_plan == (history, settings.leadership_report_history_cache_seconds)
        for task in (history, current):
            runtime.service.refresh_summary(task['report_type'], task['query'])
            queue.set_status(line.id, task, False, False)
        assert [read[:2] for read in reads[-6:]] == (
            [(date(2026, 1, 1), date(2026, 12, 1))] * 3 + [(date(2026, 12, 1), date(2026, 12, 5))] * 3
        )
        monthly = client.get(monthly_url, headers=headers).json()['data']
        assert len(monthly['rows']) == 12
        assert monthly['rows'][0]['period'] == '2026-12-01T00:00:00'
        assert monthly['rows'][0]['lot_count'] == 4
        assert monthly['rows'][-1]['period'] == '2026-01-01T00:00:00'
        assert monthly['summary']['part_count'] == 8
        reads_before = len(reads)
        runtime.service.refresh_summary(current['report_type'], current['query'])
        assert [read[:2] for read in reads[reads_before:]] == [(date(2026, 12, 1), date(2026, 12, 5))] * 3
        refreshed = client.get(monthly_url, params={'refresh': True}, headers=headers).json()['data']
        assert refreshed['rows'] == monthly['rows']
        assert refreshed['meta']['report_data']['refreshing'] is True
        assert queue.enqueued[-2:] == [(line.id, history), (line.id, current)]
        queue.set_status(line.id, history, False, True)
        queue.set_status(line.id, current, False, False)
        retained = client.get(monthly_url, headers=headers).json()['data']
        assert retained['rows'] == monthly['rows']
        assert retained['meta']['report_data']['refresh_failed'] is True

        db.execute('DELETE FROM dbo.record001')
        db.execute('INSERT INTO dbo.record001 (stime, KeyCode3, RawCondition) VALUES (?, ?, 2)',
                   ('2026-12-04 02:10:00', 'incomplete-lot'))
        runtime.service.refresh_summary(current['report_type'], current['query'])
        incomplete = client.get(monthly_url, headers=headers).json()['data']
        assert incomplete['summary'] == dict(activity=dict(empty_activity, expected_seconds=338 * 86400 - 1), lot_count=1, part_count=None, cut_length_m=None, hole_count=None, review_count=1)

        next_history, next_current = runtime.service.monthly_periods(date(2027, 1, 1))
        assert (next_history.start, next_history.end) == (date(2026, 2, 1), date(2026, 12, 31))
        assert next_current.start == next_current.end == date(2027, 1, 1)


        class LaterClock(FixedClock):
            @classmethod
            def now(cls, tz=None):
                return super().now(tz).replace(day=15)

        monkeypatch.setattr(profile_service, 'datetime', LaterClock)
        db.execute('DELETE FROM dbo.record001')
        db.executemany('INSERT INTO dbo.record001 (stime, etime, EquipmentState, KeyCode2, WorkpieceCondition, '
                       'KeyCode3, RawCondition, RawPartCount, Dou11) VALUES (?,?,?,?,?,?,?,?,?)', [
            ('2026-11-30 23:59:50', '2026-12-01 00:00:10', 1, 'P1', 2, 'L', 1, 3, 280),
            ('2026-12-01 00:00:10', '2026-12-01 00:00:15', 1, 'P1', 2, 'L', 1, 3, 280),
            ('2026-12-01 00:00:15', '2026-12-01 00:00:20', 1, 'P2', 2, 'L', 1, 3, 320),
            ('2026-12-01 00:00:25', '2026-12-01 00:00:35', 0, 'P2', 1, '', 0, 3, 320),
            ('2026-12-01 00:00:35', '2026-12-01 00:00:45', 4, 'P2', 1, '', 0, 3, 320),
            ('2026-12-02 00:00:00', '2026-12-02 00:00:03', 3, 'P3', 4, 'L', 1, 3, 40),
            ('2026-12-02 00:01:00', '2026-12-02 00:01:05', 2, 'P3', 3, 'L', 2, 3, 40),
            ('2026-12-14 07:14:48', '2026-12-14 07:14:50', 0, 'P2', 1, '', 0, 7, 280),
        ])
        for day in ('2026-12-01', '2026-12-02', '2026-12-14'):
            runtime.service.refresh_summary(profile_service.LOT_REPORT, {'start': day, 'end': day})
        active = dict(start='2026-12-01', end='2026-12-01', task_status='active')
        report = client.get(url, headers=headers, params=active).json()['data']
        assert report['total'] == 0 and report['task_total'] == report['active_count'] == 1
        assert report['exception_count'] == 0
        assert client.get(url, headers=headers, params={**active, 'task_status': 'unknown'}).status_code == 422
        task = report['tasks'][0]
        assert task['completed_parts'] == 2 and task['period_parts'] == 1 and task['completed_at'] is None
        assert task['remaining_parts'] == 1
        assert round(task['completion_percent'], 1) == 66.7
        metrics = report['summary']['activity']
        assert metrics['completed_parts'] == 1 and metrics['part_length_m'] == 0.32
        assert metrics['running'] == 20 and metrics['utilization'] == 50
        assert [span['state'] for span in report['timeline']] == [1, 0, 4]
        assert report['trend'][0]['activity'] == dict(metrics, expected_seconds=3600, coverage=round(100*40/3600, 4))
        before_filter = len(reads)
        filtered = client.get(url, headers=headers, params={**active, 'task_status': 'completed'}).json()['data']
        assert filtered['task_total'] == 0 and filtered['summary'] == report['summary']
        assert len(reads) == before_filter
        exception = runtime.service.report(date(2026, 12, 2), date(2026, 12, 2), 1, 20)
        assert exception.exception_count == 1 and exception.tasks[0].status == 'exception'
        assert exception.tasks[0].hole_count is None and exception.tasks[0].cut_length_m is None
        assert exception.summary.activity.abnormal_parts == exception.summary.activity.unfinished_parts == 1
        idle = runtime.service.report(date(2026, 12, 14), date(2026, 12, 14), 1, 20)
        assert idle.task_total == idle.summary.activity.completed_parts == idle.summary.activity.running == 0
        assert idle.summary.activity.idle == 2 and idle.summary.activity.utilization == 0
        monkeypatch.setattr(profile_service, 'datetime', FixedClock)
        for task in (history, current):
            runtime.service.refresh_summary(task['report_type'], task['query'])
        months = runtime.service.monthly_report()
        assert months.rows[1].activity.running == 10 and months.rows[0].activity.running == 20
        assert months.summary.activity.completed_parts == 2 and months.summary.activity.part_length_m == 0.6
        assert months.summary.activity.utilization == round(100 * 30 / 58, 2)
