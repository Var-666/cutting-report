from datetime import date

import pytest
from pydantic import ValidationError

from app.modules.welding.models import WeldingQuery
from app.modules.welding.repository import (
    WeldingRepository,
    job_aggregate,
    job_conditions,
)
from app.modules.welding.service import WeldingService, mapped_row, summary_values
from tests.welding_report_fixtures import query, report_data


def test_interval_and_pagination_validation():
    assert query().bounds == ('2026-10-01 00:00:00', '2026-11-01 00:00:00')
    for changes in [{'page_size': 101}, {'page': 0}, {'robot_no': -1}, {'device_no': -1},
                    {'end': date(2026, 9, 1)}, {'end': date(2027, 10, 2)}, {'unknown': 'field'}]:
        with pytest.raises(ValidationError):
            WeldingQuery.model_validate({**query().model_dump(), **changes})


def test_parameters_are_bound_and_zero_device_robot_are_preserved():
    value = "project' OR 1=1 --"
    where, params = job_conditions(query(device_no=0, robot_no=0, project_no=value, part_state=3))
    assert value not in where and value in params
    assert 'j.device_no = %s' in where and 'j.robot_no = %s' in where
    assert params[2:4] == (0, 0)
    assert 'EXISTS' in where and 'JOIN' not in where and 'p.state = %s' in where
    aggregate = job_aggregate()
    assert 'state = 1' not in aggregate
    assert 'wrap_angle_lenght' not in aggregate
    assert 'NULLIF' in aggregate and 'COUNT(DISTINCT' in aggregate


def test_zero_job_measurements_keep_raw_values_but_do_not_contribute_to_production():
    row = mapped_row(dict(serial_number='A', weld_lenght=0, used_time=0,
                          start_time='2026-10-01 00:00:00', end_time='2026-10-01 00:05:00'), 'jobs')
    assert row['weld_lenght'] == row['used_time'] == 0
    assert row['weld_length_m'] is row['working_hours'] is None
    assert row['quality_reasons'] == ['长度为空或非正', '用时未记录或无效']


@pytest.mark.parametrize('code,label', [(0, '平焊包角'), (1, '平焊'), (2, '立焊包角'), (3, '立焊'), (8, '未知类型（8）')])
def test_units_types_unknown_state_and_anomalies(code, label):
    row = mapped_row({'id': 1, 'weld_type': code, 'state': 3, 'serial_number': 'Unknown', 'weld_lenght': 2013.659122,
                      'used_time': 3600, 'start_time': '2026-10-01 00:00:00', 'end_time': 'bad'}, 'jobs')
    assert row['weld_length_m'] == pytest.approx(2.013659122)
    assert row['working_hours'] == 1
    assert row['state_label'] == '待确认（3）'
    assert row['weld_type_label'] == label
    assert '流水号无效' in row['quality_reasons'] and '结束时间无效' in row['quality_reasons']
    assert mapped_row({'weld_lenght': None}, 'jobs')['weld_length_m'] is None
    assert mapped_row({'weld_lenght': -1}, 'jobs')['weld_length_m'] is None
    summary = summary_values({'flat_wrap_length_m': 1, 'vertical_wrap_length_m': 2})
    assert summary['wrap_length_m'] == 3 and summary['completed_part_count'] is None


def test_aggregate_validates_time_once_per_source_row():
    from app.modules.welding.repository import job_source
    source, values = job_source(query(device_no=0))
    assert 'device_no = %s' in source and values[0] == 0
    assert 'AS valid_end_time' in source and 'LIMIT 18446744073709551615' in source
    aggregate = job_aggregate()
    assert 'REGEXP' not in aggregate and 'j.valid_end_time' in aggregate


def test_ambiguous_part_seams_do_not_return_guessed_records():
    class Session:
        def fetch(self, sql, values, **kwargs):
            assert sql.startswith('SELECT COUNT(*)') and values == ('duplicate',)
            return [{'total': 2}]
    repository = WeldingRepository(None)
    assert repository.seams(Session(), {'serial_number': 'duplicate'}, 1, 20) == ([], 0, True)
    assert repository.seams(Session(), {'serial_number': 'Unknown'}, 1, 20) == ([], 0, True)


def test_exact_serial_association_does_not_require_unverified_robot_mapping():
    calls = []
    class Session:
        def fetch(self, sql, values, **kwargs):
            calls.append((sql, values))
            return [{'id': 2, 'robot_no': 2}] if 'LIMIT' in sql else [{'total': 1}]
    rows, total, ambiguous = WeldingRepository(None).seams(Session(), {'serial_number': 'full-serial'}, 2, 20)
    assert not ambiguous and total == 1 and rows[0]['robot_no'] == 2
    assert calls[-1][1] == ('full-serial', 20, 20)
    assert 'robot_no =' not in calls[-1][0]


def test_analysis_version_ignores_paging_but_tracks_filters_and_association():
    from copy import deepcopy
    data = {**report_data(), 'equipment': []}
    version = WeldingService.version(data)
    reordered = deepcopy(data)
    reordered['query'].update(page=2, sort_by='length', descending=False)
    assert WeldingService.version(reordered) == version
    reordered['query']['device_no'] = 0
    assert WeldingService.version(reordered) != version
    changed = deepcopy(data)
    changed['meta']['ambiguous_part_count'] = 1
    assert WeldingService.version(changed) != version


def test_jobs_reuse_snapshot_source_count_including_invalid_time_candidates():
    calls = []
    class Session:
        def fetch(self, sql, values=(), **kwargs):
            calls.append((sql, values))
            assert not sql.startswith('SELECT COUNT')
            return [{'id': 2, 'stations': '[[1,2]]'}]
    rows, total = WeldingRepository(None).jobs(Session(), query(page=2, page_size=1), total=3)
    assert total == 3 and rows == [{'id': 2, 'stations': [{'device_no': 1, 'robot_no': 2}]}] and len(calls) == 1
    assert calls[0][1][-2:] == (1, 1)
    assert WeldingRepository(None).jobs(Session(), query(), total=3, limit=3) == ([], 3)
    assert len(calls) == 1
