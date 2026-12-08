import pytest
from app.config import Settings
from app.modules.reports.analysis.llm import LlmService
from app.modules.reports.analysis.workshop import build_context


def _model_response(monkeypatch, raw_content):
    requests = []
    class FakeResponse:
        def raise_for_status(self):
            pass
        def json(self):
            return {'choices': [{'message': {'content': raw_content}}]}
    class FakeClient:
        def __init__(self, **_kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def post(self, _url, **kwargs):
            requests.append(kwargs['json'])
            return FakeResponse()
    monkeypatch.setattr('app.modules.reports.analysis.llm.httpx.Client', FakeClient)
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
