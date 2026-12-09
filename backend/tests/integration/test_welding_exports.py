
import httpx
import pytest

from app.modules.welding.export import WeldingExport, csv_bytes
from app.modules.welding.service import WeldingService
from tests.line_fixtures import welding_settings
from tests.welding_report_fixtures import query, report_data, stub_welding_model


def test_export_reuses_matching_persisted_success_after_restart(state_database, tmp_path, monkeypatch):
    from app.models.domain import to_primitive
    from app.modules.reports.repository import MetadataRepository
    cfg = welding_settings(project_root=tmp_path, llm_enabled=True, llm_base_url='http://model.test/v1')
    def build():
        return WeldingService(cfg, None, analyses=MetadataRepository(state_database, device_id=cfg.device_id, analysis_scope='welding:export'))
    stub_welding_model(monkeypatch, lambda _: dict(
        overview='原有焊接分析', features='原有特征', alerts='原有关注', suggestions='核对记录'))
    original = {**report_data(), 'equipment': [], 'data_version': 'a' * 64}
    first = to_primitive(build().analyze_report('jobs', query(), original, 'a' * 64))
    restarted = build()
    current = {**report_data(), 'equipment': [], 'data_version': 'b' * 64}
    current['summary']['job_count'] = 987654321
    attempts = []

    def unavailable(context):
        attempts.append(context)
        raise httpx.ReadTimeout('fixture model outage')

    stub_welding_model(monkeypatch, unavailable)
    exporter = WeldingExport(cfg, restarted, None)
    content, _ = exporter.prepare_report('jobs', query(), 'html', original)
    html = content.decode()
    assert '原有焊接分析' in html
    assert first['generated_at'] in html and '已缓存' in html
    assert not attempts
    content, _ = exporter.prepare_report('jobs', query(), 'html', current)
    html = content.decode()
    assert '987654321' in html and '历史分析与本次导出统计不匹配' in html
    assert '原有焊接分析' not in html
    assert len(attempts) == 1


def test_exports_cover_all_filters_escape_text_and_enforce_limits(tmp_path):
    data = report_data()
    data['data_version'] = 'matching'
    data['summary']['job_count'] = 1
    data['items'].append({'id': 2, 'end_time': '2026-10-01 25:00:00'})
    data['total'] = 2
    data['meta']['quality']['invalid_time_rows'] = 1
    class Service:
        def read_for_export(self, kind, selected, *, row_limit, include_closing_comparison):
            assert kind == 'jobs' and row_limit in (5001, 100001)
            assert include_closing_comparison is (row_limit == 5001)
            return data
        def analyze_report(self, kind, selected, report, version):
            if version == 'matching':
                return {'mode': 'model', 'status': 'success', 'data_version': version, 'overview': '焊接产出简报',
                        'features': '工艺分布', 'alerts': '数据核查', 'suggestions': '核对记录'}
    class Pdf:
        def render(self, path):
            assert '&lt;script&gt;' in path.read_text()
            assert '焊接产出简报' in path.read_text()
            result = path.with_suffix('.pdf')
            result.write_bytes(b'%PDF-test')
            return result
    export = WeldingExport(welding_settings(project_root=tmp_path), Service(), Pdf())
    csv, _ = export.generate('jobs', query(), 'csv')
    assert csv.startswith(b'\xef\xbb\xbf') and '工件流水号' in csv.decode('utf-8-sig')
    html, _ = export.generate('jobs', query(), 'html')
    assert b'&lt;script&gt;' in html and b'<script>alert' not in html
    assert '焊接产出简报' in html.decode()
    assert '焊接作业明细（2行）' in html.decode()
    assert '<strong>1</strong><small>次</small>' in html.decode()
    assert '时间无效 1' in html.decode()
    assert '这些记录不计入本期作业次数' not in html.decode()
    pdf, media = export.generate('jobs', query(), 'pdf')
    assert pdf == b'%PDF-test' and media == 'application/pdf'
    data['data_version'] = 'changed'
    html, _ = export.generate('jobs', query(), 'html')
    assert '焊接产出简报' not in html.decode()
    data['total'] = 5001
    with pytest.raises(ValueError, match='超过5,000'):
        export.generate('jobs', query(), 'html')
    escaped = csv_bytes([('text', '内容'), ('number', '数值')], [{'text': ' =HYPERLINK("bad")', 'number': -2}], [])
    assert "' =HYPERLINK" in escaped.decode() and ',-2' in escaped.decode()


def test_project_daily_csv_and_html_export_one_table_without_analysis(tmp_path):
    selected = query().model_copy(update={'group_by_project': True})
    data = report_data()
    data.update(query=selected.model_dump(mode='json'), data_version='tested', total=1, items=[{
        'production_date': '2026-10-01', 'project_no': None, 'project_name': None, 'project_status': 'ambiguous',
        'weld_length_m': 12.5, 'involved_part_count': 2, 'welding_time': 2.5, 'waiting_time': None,
    }])
    class Service:
        def read_for_export(self, kind, query, *, row_limit, include_closing_comparison):
            assert kind == 'daily' and query.group_by_project
            assert not include_closing_comparison
            return data
    export = WeldingExport(welding_settings(project_root=tmp_path), Service(), None)
    csv, _ = export.generate('daily', selected, 'csv')
    assert csv.decode('utf-8-sig').splitlines()[-2:] == [
        '生产日期,项目号,项目名称,焊接长度(m),焊接时间(h),焊接件数,等待时长(h)',
        '2026-10-01,归属待核实,—,12.5,2.5,2,待核实',
    ]
    html, _ = export.generate('daily', selected, 'html')
    assert html.count(b'<table>') == 1
    assert '归属待核实' in html.decode()
    assert '智能分析' not in html.decode()


def test_production_exports_join_participating_device_numbers_on_the_same_row(tmp_path):
    from csv import DictReader

    selected = query()
    fields = {'project_no': 'P1', 'project_name': '演示项目', 'project_status': 'linked'}
    data = report_data()
    data.update(total=3, items=[
        {**fields, 'id': 1, 'device_no': 0, 'stations': [
            {'device_no': 0, 'robot_no': 2}, {'device_no': 1, 'robot_no': 2}, {'device_no': 1, 'robot_no': 3},
        ]},
        {**fields, 'id': 2, 'device_no': 0},
        {**fields, 'id': 3, 'device_no': None},
    ])
    exporter = WeldingExport(welding_settings(project_root=tmp_path), None)
    csv, _ = exporter.prepare_report('production', selected, 'csv', data)
    rows = list(DictReader(csv.decode('utf-8-sig').splitlines()[7:]))
    assert [row['设备号'] for row in rows] == ['0、1', '0', '未记录']
    html, _ = exporter.prepare_report('production', selected, 'html', data)
    assert all(cell in html.decode() for cell in ('<th>设备号</th>', '<td>0、1</td>', '<td>0</td>', '<td>未记录</td>'))
