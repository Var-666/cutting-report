import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from threading import Event, Lock
from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.core import report_deadline
from app.database.llm_usage import LlmUsageRepository
from app.modules.reports.analysis import execution as analysis_execution, llm as llm_service
from app.modules.alarms.analysis import AlarmAnalysisService
from app.modules.reports.analysis.execution import analysis_operation
from app.core.process_lock import FileLock
from app.modules.reports.analysis.llm import AnalysisOutputValidationError, LlmService
from app.modules.reports.analysis.workshop import build_context
from app.core.request_cancellation import (
    SqlRequestCancelled, bind_request_id, reset_request_id, sql_request_cancellations,
)


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    for module in (llm_service, analysis_execution, report_deadline):
        monkeypatch.setattr(module, 'monotonic', lambda: clock.now)
    monkeypatch.setattr(llm_service, 'sleep', lambda seconds: setattr(clock, 'now', clock.now + seconds))
    monkeypatch.setattr(llm_service, 'uniform', lambda *_args: 0)
    return clock


@pytest.fixture
def settings(tmp_path):
    return Settings(project_root=tmp_path, llm_enabled=True, llm_base_url='http://llm.test',
                    llm_api_key='secret-key-must-not-be-logged', llm_max_concurrent=10, llm_timeout=180)


def mock_http(monkeypatch, handler):
    original_client = httpx.Client
    monkeypatch.setattr(llm_service.httpx, 'Client',
                        lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))


def envelope(scenario='report'):
    content = (dict(headline='无任务记录', summary='本期无有效任务，无法评价生产表现。', key_metric_ids=[], findings=[], actions=[])
               if scenario == 'report' else {'summary': '无告警', 'findings': [], 'actions': [], 'limitations': []})
    return {'choices': [{'message': {'content': json.dumps(content)}}], 'usage': {'total_tokens': 9}}


def analyze(state_database, settings, scenario='report'):
    if scenario == 'report':
        return LlmService(settings, database=state_database).analyze_context('workshop', build_context('2026-08-18', []))
    return AlarmAnalysisService(settings, database=state_database).analyze([])


@pytest.mark.parametrize('scenario', ['report', 'alarm'])
def test_throttled_calls_recover_with_honest_usage_and_no_capacity_held_during_backoff(state_database,
    settings, clock, monkeypatch, caplog, scenario,
):
    permit = FileLock(settings.data_dir / '.coordination' / 'model-0.lock')
    caplog.set_level(logging.INFO)
    requests, responses, sent_at = [], [], []
    sleeps = []
    original_sleep = llm_service.sleep

    def sleep(seconds):
        assert permit.acquire(blocking=False), 'throttle backoff must leave capacity for other rounds'
        permit.release()
        sleeps.append(seconds)
        original_sleep(seconds)

    monkeypatch.setattr(llm_service, 'sleep', sleep)

    def respond(request):
        assert not permit.acquire(blocking=False)
        requests.append(json.loads(request.content))
        sent_at.append(clock.now)
        if len(requests) < 3:
            response = httpx.Response(429, headers={'Retry-After': str(len(requests) + 1), 'x-request-id': 'provider-429'},
                                      json={'error': 'sensitive upstream body'})
        else:
            response = httpx.Response(200, json=envelope(scenario))
        responses.append(response)
        return response

    mock_http(monkeypatch, respond)
    analyze(state_database, settings, scenario)
    assert sent_at == [1000, 1002, 1005], 'each retry must respect the provider wait'
    assert requests[0] == requests[1] == requests[2]
    assert all(response.is_closed for response in responses)
    assert sum(sleeps) == pytest.approx(5)
    assert permit.acquire(blocking=False)
    permit.release()
    assert LlmUsageRepository(state_database).summary() == {
        'call_count': 3, 'metered_count': 1, 'total_tokens': 9,
    }
    with LlmUsageRepository(state_database).connect() as connection:
        rows = connection.execute('SELECT status, scene FROM llm_usage_calls ORDER BY id').fetchall()
    assert [row['status'] for row in rows] == ['failed', 'failed', 'responded']
    assert {row['scene'] for row in rows} == {'workshop' if scenario == 'report' else 'alarm'}
    logs = [record.getMessage() for record in caplog.records if record.name == "app.services.llm_service"]
    assert len([line for line in logs if line.startswith('model HTTP attempt:')]) == 3
    assert any('attempts=3 outcome=success' in line for line in logs)
    assert 'upstream_request_id=provider-429' in caplog.text
    assert 'sensitive upstream body' not in caplog.text
    assert settings.llm_api_key not in caplog.text


@pytest.mark.parametrize('scenario', ['report', 'alarm'])
def test_persistent_throttling_stops_after_two_retries(state_database, settings, clock, monkeypatch, scenario):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(429)

    mock_http(monkeypatch, respond)
    with pytest.raises(httpx.HTTPStatusError) as error:
        analyze(state_database, settings, scenario)
    assert error.value.response.status_code == 429
    assert len(requests) == 3
    assert clock.now == 1015, 'fallback waits grow from five to ten seconds'
    assert LlmUsageRepository(state_database).summary()['call_count'] == 3


@pytest.mark.parametrize('failure', [401, 403, 500, 503, 'read_timeout', 'connect_error'])
def test_only_explicit_throttling_is_retried(state_database, settings, clock, monkeypatch, failure):
    requests = []

    def respond(request):
        requests.append(request)
        if failure == 'read_timeout':
            raise httpx.ReadTimeout('read timed out', request=request)
        if failure == 'connect_error':
            raise httpx.ConnectError('connection failed', request=request)
        return httpx.Response(failure)

    mock_http(monkeypatch, respond)
    with pytest.raises(httpx.HTTPError):
        analyze(state_database, settings)
    assert len(requests) == 1, 'an ambiguous timeout must not duplicate upstream generation'
    assert clock.now == 1000
    assert LlmUsageRepository(state_database).summary()['call_count'] == 1


@pytest.mark.parametrize('malformed', ['envelope', 'analysis'])
def test_invalid_output_has_one_correction_but_invalid_envelopes_are_not_retried(state_database, settings, clock, monkeypatch, malformed):
    requests = []

    def respond(request):
        requests.append(request)
        if malformed == 'envelope':
            return httpx.Response(200, text='not JSON')
        return httpx.Response(200, json={'choices': [{'message': {'content': '{}'}}]})

    mock_http(monkeypatch, respond)
    with pytest.raises(AnalysisOutputValidationError):
        analyze(state_database, settings)
    assert len(requests) == (1 if malformed == 'envelope' else 2)


@pytest.mark.parametrize('failure', ['candidate', 'evidence', 'placeholder', 'json', 'blank'])
def test_validation_feedback_recovers_once_with_grounded_values_and_honest_usage(state_database, settings, clock, monkeypatch, failure):
    from dataclasses import replace
    from decimal import Decimal
    from app.models.domain import WorkshopRecord
    from app.modules.reports.analysis.common import normalize_analysis_context
    row = WorkshopRecord('task', 'P', None, None, 'program', Decimal('1712.1'), Decimal('185.6'), Decimal('31807'))
    context = normalize_analysis_context(build_context('2026-08-18', [row]))[0]
    content = dict(headline='生产记录', summary='核对实际生产记录。', key_metric_ids=[],
                   findings=[dict(candidate_id='C_production', title='生产记录', detail='核对记录。')], actions=[])
    broken = dict(content)
    if failure == 'candidate': broken['findings'] = [content['findings'][0] | {'candidate_id': 'C_unknown'}]
    if failure == 'placeholder': broken['summary'] = '切割时长{{F999}}。'
    if failure == 'evidence': broken['findings'] = [content['findings'][0] | {'evidence_ids': ['F999']}]
    raw = 'not JSON' if failure == 'json' else ' ' if failure == 'blank' else json.dumps(broken)
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        clock.now += 5
        valid = dict(content, summary='切割长度{{F002}}；切割时长{{F003}}。')
        output = raw if len(requests) == 1 else json.dumps(valid)
        return httpx.Response(200, json={'choices': [{'message': {'content': output}}],
                                       'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})
    mock_http(monkeypatch, respond)
    result = LlmService(settings, database=state_database).analyze_context('workshop', context)
    assert result.overview == '切割长度1,712.1 米；切割时长08:50:07。'
    assert result.brief['findings'][0]['evidence_ids'] == ['F001', 'F002', 'F003']
    assert len(requests) == 2
    assert requests[1]['messages'][-2] == {'role': 'assistant', 'content': raw}
    assert '校验原因' in requests[1]['messages'][-1]['content']
    assert requests[0]['messages'] == requests[1]['messages'][:2]
    schema = json.loads(requests[0]['messages'][1]['content'])['output_schema']
    assert schema['$defs']['BriefFindingInput']['properties']['candidate_id']['enum'] == [item['id'] for item in context['candidates']]
    assert 'evidence_ids' not in schema['$defs']['BriefFindingInput']['properties']
    assert LlmUsageRepository(state_database).summary()['call_count'] == 2
    assert LlmUsageRepository(state_database).summary()['total_tokens'] == 30


def test_output_correction_shares_the_original_deadline(state_database, settings, clock, monkeypatch):
    from dataclasses import replace
    requests = []
    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            clock.now += 4
            return httpx.Response(200, json={'choices': [{'message': {'content': '{}'}}]})
        assert request.extensions['timeout']['read'] == 2
        return httpx.Response(200, json=envelope())
    mock_http(monkeypatch, respond)
    analyze(state_database, replace(settings, llm_queue_timeout_seconds=1, llm_timeout=5))
    assert len(requests) == 2


def test_output_correction_respects_input_capacity_before_a_second_call(state_database, settings, clock, monkeypatch):
    from dataclasses import replace
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'choices': [{'message': {'content': 'x' * 10000}}]})
    mock_http(monkeypatch, respond)
    with pytest.raises(AnalysisOutputValidationError):
        analyze(state_database, replace(settings, llm_max_input_chars=10000))
    assert len(requests) == 1


@pytest.mark.parametrize('value, expected', [('7', 7), ('0', 0), ('-1', 5), ('invalid', 5), ('', 5)])
def test_retry_after_seconds_or_invalid_header_fallback(clock, value, expected):
    assert llm_service._retry_delay(httpx.Response(429, headers={'Retry-After': value}), 1) == expected


def test_retry_after_http_date_is_respected(clock):
    future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
    assert 59 <= llm_service._retry_delay(httpx.Response(429, headers={'Retry-After': future}), 1) <= 60
    past = format_datetime(datetime.now(timezone.utc) - timedelta(seconds=60), usegmt=True)
    assert llm_service._retry_delay(httpx.Response(429, headers={'Retry-After': past}), 1) == 0


def test_retry_is_not_sent_early_when_retry_after_exceeds_remaining_budget(state_database, settings, clock, monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(429, headers={'Retry-After': '100'})

    mock_http(monkeypatch, respond)
    with report_deadline.report_deadline(3):
        with pytest.raises(httpx.HTTPStatusError):
            analyze(state_database, settings)
    assert len(requests) == 1
    assert clock.now == 1000


def test_retry_uses_remaining_round_budget_and_logs_final_analysis_result(state_database, settings, clock, monkeypatch, caplog):
    timeouts = []
    caplog.set_level(logging.INFO)

    def respond(request):
        timeouts.append(request.extensions['timeout'])
        clock.now += 2 if len(timeouts) == 1 else 3
        if len(timeouts) == 1:
            return httpx.Response(429, headers={'Retry-After': '2'})
        return httpx.Response(200, json=envelope())

    mock_http(monkeypatch, respond)
    with report_deadline.report_deadline(8):
        with analysis_operation(settings, 'workshop', '2026-10-19'):
            analyze(state_database, settings)
            assert report_deadline.remaining_seconds() == 1
    assert [item['read'] for item in timeouts] == [8, 4]
    message = next(record.getMessage() for record in caplog.records if 'report analysis timing:' in record.getMessage())
    assert 'outcome=success' in message
    assert 'model_attempts=2 retry_wait_ms=2000' in message
    assert 'model_ms=5000' in message
    assert 'total_ms=7000' in message
    ids = {part.split('=', 1)[1] for record in caplog.records
           if record.name in ("app.services.llm_service", "app.services.analysis_execution")
           for part in record.getMessage().split() if part.startswith('analysis_id=')}
    assert len(ids) == 1, 'attempts and final analysis outcome must be traceable to the same round'


def test_cancellation_during_backoff_prevents_another_paid_attempt(state_database, settings, clock, monkeypatch):
    execution = sql_request_cancellations.activate('retry')
    token = bind_request_id(execution)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(429, headers={'Retry-After': '5'})

    def sleep(seconds):
        clock.now += seconds
        sql_request_cancellations.cancel(execution)

    mock_http(monkeypatch, respond)
    monkeypatch.setattr(llm_service, 'sleep', sleep)
    try:
        with pytest.raises(SqlRequestCancelled):
            analyze(state_database, settings)
    finally:
        reset_request_id(token)
        sql_request_cancellations.finish(execution)
    assert len(requests) == 1
    assert LlmUsageRepository(state_database).summary()['call_count'] == 1


def test_another_round_can_finish_while_previous_round_is_in_backoff(state_database, settings, clock, monkeypatch):
    waiting, release, second_done = Event(), Event(), Event()
    lock = Lock()
    requests = []

    def respond(request):
        with lock:
            requests.append(request)
            first = len(requests) == 1
        return httpx.Response(429) if first else httpx.Response(200, json=envelope())

    def wait(_delay):
        waiting.set()
        assert release.wait(3)

    def second():
        analyze(state_database, settings)
        second_done.set()

    mock_http(monkeypatch, respond)
    def sleep(delay):
        wait(delay)
        clock.now += delay
    monkeypatch.setattr(llm_service, 'sleep', sleep)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(analyze, state_database, settings)
        try:
            assert waiting.wait(1)
            following = executor.submit(second)
            assert second_done.wait(1), 'a throttled round must not stall the following round'
        finally:
            release.set()
        first.result(timeout=2)
        following.result(timeout=2)
    assert len(requests) == 3
    assert LlmUsageRepository(state_database).summary()['call_count'] == 3
