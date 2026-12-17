import json

import httpx
import pytest
from httpx import Client
from app.config import Settings
from app.modules.reports.analysis.llm import LlmService
from app.modules.reports.analysis.workshop import build_context


def mock_http(monkeypatch, handler):
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: Client(transport=httpx.MockTransport(handler), **kwargs))


def _model_response(monkeypatch, raw_content, *, usage=None):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        body = {'choices': [{'message': {'content': raw_content}}]}
        if usage is not None:
            body['usage'] = usage
        return httpx.Response(200, json=body)

    mock_http(monkeypatch, respond)
    return requests


def _service(state_database, tmp_path):
    return LlmService(Settings(project_root=tmp_path, llm_enabled=True, llm_api_key='test-key',
                              llm_base_url='http://llm.test'), database=state_database)


def draft(**changes):
    return dict(headline='当前周期无任务记录', summary='无有效数据，无法评价生产表现。',
                key_metric_ids=[], findings=[], actions=[], **changes)


@pytest.fixture
def duration_context():
    from datetime import date, datetime
    from decimal import Decimal
    from app.models.domain import WorkshopRecord
    from app.modules.reports.analysis.common import normalize_analysis_context
    row = WorkshopRecord('task-A', 'P', None, None, 'program', Decimal('10'), Decimal('0'), Decimal('3600'),
        production_date=date(2026, 11, 10), production_time=datetime(2026, 11, 10, 10, 30))
    return normalize_analysis_context(build_context('2026-11-10', [row]))[0]
