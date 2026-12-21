from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Annotated, Literal, cast
from time import monotonic
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError

from app.api.route_policy import scoped_route
from app.api.validation import Validation
from app.api.auth import require_admin
from app.api.runtime import application_state, runtime_state
from app.runtime.production_lines import resolve_line_service
from app.modules.reports.snapshots import SnapshotRefreshBusy, SnapshotRefreshRejected, SnapshotRefreshFailed
from app.api.workloads import WorkloadRoute, query_requests, snapshot_requests, analysis_requests, pdf_requests
from app.models.domain import to_primitive
from app.modules.welding.models import WeldingAnalysisRequest, WeldingDailyWaitQuery, WeldingQuery, ReportType
from app.models.contracts import ApiEnvelope
from app.models.report_contracts import ReportAnalysis
from app.modules.welding.contracts import WeldingDailyReport, WeldingJobsReport, WeldingPartsReport, WeldingEquipmentReport, WeldingMonthlyReport, WeldingPart, WeldingHealth
from app.modules.welding.contracts import WeldingDailyWait, WeldingWorkpieceJobs, WeldingWorkpiecesReport
from app.database.mysql import MySqlUnavailable
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.modules.reports.pdf import PdfRenderError
from app.core.request_cancellation import SqlRequestCancelled
from app.modules.welding.export import WeldingExport, WeldingExportType, csv_bytes, COLUMNS, data_only_export
from app.modules.welding.service import WeldingService, WorkpieceSnapshotChanged


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.welding')


router = APIRouter(
    prefix='/api/v1/welding', tags=['welding'], dependencies=[Depends(require_admin)],
    route_class=scoped_route('line', line_types=('welding',), validation=Validation.PARAMETERS),
)

# Keep parse_query's duplicate/unknown-key checks; describe its existing model without a second parser.
_query_schema = WeldingQuery.model_json_schema()
WELD_QUERY_PARAMETERS = [
    {'name': name, 'in': 'query', 'required': name in _query_schema.get('required', []), 'schema': schema}
    for name, schema in _query_schema['properties'].items()
]
WELD_REPORT_QUERY = {'parameters': [*WELD_QUERY_PARAMETERS,
    {'name': 'refresh', 'in': 'query', 'required': False, 'schema': {'type': 'boolean', 'default': False}}]}


def service(request: Request) -> WeldingService:
    selected = request.headers.get('X-Production-Line')
    if not selected:
        raise HTTPException(status_code=422, detail='必须明确指定焊接产线')
    try:
        instance = resolve_line_service(runtime_state(request), selected)
    except ValueError:
        raise HTTPException(status_code=503, detail='焊接产线未登记或已停用') from None
    if runtime_state(request).catalog.get(selected).type != "welding":
        raise HTTPException(status_code=403, detail='当前产线不支持焊接业务')
    return cast(WeldingService, instance)


@contextmanager
def source_errors():
    try:
        yield
    except SnapshotRefreshFailed as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-Report-Error': 'source_unavailable'}) from None
    except SnapshotRefreshBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'Retry-After': '5', 'X-Report-Error': 'snapshot_refresh_busy', 'X-Welding-Error': 'snapshot_refresh_busy'}) from None
    except SnapshotRefreshRejected as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-Report-Error': 'snapshot_queue_full', 'X-Welding-Error': 'snapshot_queue_full'}) from None
    except MySqlUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-Report-Error': exc.category, 'X-Welding-Error': exc.category}) from None
    except WorkpieceSnapshotChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc), headers={'X-Report-Error': 'workpiece_snapshot_changed'}) from None
    except AnalysisUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'Retry-After': '60'}) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except PdfRenderError:
        raise HTTPException(status_code=503, detail='PDF生成失败或服务繁忙，请重试或导出HTML') from None


def parse_query(request: Request, *, ignore_version: bool = False, preserve_serial: bool = False,
                extra_parameters: tuple[str, ...] = ()) -> WeldingQuery:
    ignored = {'format', 'report_type', 'refresh', *extra_parameters} | ({'data_version'} if ignore_version else set())
    values = {}
    for key in request.query_params:
        entries = request.query_params.getlist(key)
        if len(entries) != 1:
            raise HTTPException(status_code=422, detail='查询参数不允许重复')
        if key == 'refresh' and entries[0] not in ('true', 'false'):
            raise HTTPException(status_code=422, detail='刷新参数无效')
        if key not in ignored:
            values[key] = entries[0]
    try:
        query = WeldingQuery.model_validate(values)
        return query.model_copy(update={'serial_number': values.get('serial_number', '')}) if preserve_serial else query
    except ValidationError:
        raise HTTPException(status_code=422, detail='日期、分页或筛选参数无效，请检查查询条件') from None


def response(request: Request, data) -> dict:
    return {'success': True, 'data': to_primitive(data), 'request_id': getattr(request.state, 'request_id', '')}


@query_requests.route(router.get('/health', response_model=None, responses={200: {'model': ApiEnvelope[WeldingHealth]}}))
def health(request: Request):
    with source_errors():
        return response(request, service(request).health())


def _page_pool(instance: WeldingService) -> WorkloadRoute:
    snapshots = instance.snapshot_service
    return snapshot_requests if snapshots is not None and snapshots.coordination is not None else query_requests


async def _read_page(instance: WeldingService, kind: str, query: WeldingQuery, request: Request, *, force: bool = False):
    pool = _page_pool(instance)
    if kind == 'dashboard':
        return await pool.run_sync(instance.dashboard, query, **({'force': True} if force else {}), _request=request)
    if kind == 'monthly':
        return await pool.run_sync(instance.monthly_page, query, force=force, _request=request)
    if kind == 'workpieces':
        return await pool.run_sync(instance.workpieces_page, query, force=force, _request=request)
    return await pool.run_sync(instance.page, kind, query, **({'force': True} if force else {}), _request=request)


async def _page_response(request: Request, kind: str):
    started = monotonic()
    query = None
    instance = None
    try:
        query = parse_query(request)
        instance = service(request)
        with source_errors():
            data = await _read_page(instance, kind, query, request, force=request.query_params.get('refresh') == 'true')
        return response(request, data)
    finally:
        logger.info('welding page request line=%s report_type=%s start=%s end=%s request_id=%s elapsed_ms=%d',
                    instance.settings.device_id if instance else None, kind,
                    query.start if query else None, query.end if query else None,
                    getattr(request.state, 'request_id', None), round((monotonic() - started) * 1000))


@router.get('/dashboard', response_model=None, responses={200: {'model': ApiEnvelope[WeldingJobsReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def dashboard(request: Request):
    return await _page_response(request, 'dashboard')


@router.get('/statistics/daily', response_model=None, responses={200: {'model': ApiEnvelope[WeldingDailyReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def daily(request: Request):
    return await _page_response(request, 'daily')


@router.get('/statistics/daily-wait', response_model=None, responses={200: {'model': ApiEnvelope[WeldingDailyWait]}})
async def daily_wait(request: Request, reply: Response, query: Annotated[WeldingDailyWaitQuery, Query()]):
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise HTTPException(status_code=422, detail='查询参数不允许重复')
    instance = service(request)
    with source_errors():
        result = await _page_pool(instance).run_sync(instance.daily_wait, query.day, query.device_no,
                                                     force=query.refresh, _request=request)
    reply.headers['Cache-Control'] = 'no-store'
    return response(request, result.model_dump(mode='json', exclude_unset=True))


@router.get('/parts', response_model=None, responses={200: {'model': ApiEnvelope[WeldingPartsReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def parts(request: Request):
    return await _page_response(request, 'parts')


@router.get('/statistics/monthly', response_model=None, responses={200: {'model': ApiEnvelope[WeldingMonthlyReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def monthly(request: Request):
    return await _page_response(request, 'monthly')


@router.get('/jobs', response_model=None, responses={200: {'model': ApiEnvelope[WeldingJobsReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def jobs(request: Request):
    return await _page_response(request, 'jobs')


@router.get('/workpieces', response_model=None, responses={200: {'model': ApiEnvelope[WeldingWorkpiecesReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def workpieces(request: Request):
    return await _page_response(request, 'workpieces')


@router.get('/workpieces/jobs', response_model=None, responses={200: {'model': ApiEnvelope[WeldingWorkpieceJobs]}},
            openapi_extra={'parameters': WELD_QUERY_PARAMETERS})
async def workpiece_jobs(
    request: Request,
    snapshot_version: str | None = Query(None, pattern=r'^[0-9a-f]{64}$'),
    workpiece_serial: str | None = Query(None, min_length=1, max_length=255),
    detail_page: int = Query(1, ge=1, le=100000),
    detail_page_size: int = Query(10, ge=1, le=100),
):
    query = parse_query(request, preserve_serial=snapshot_version is None,
                        extra_parameters=('snapshot_version', 'workpiece_serial', 'detail_page', 'detail_page_size'))
    instance = service(request)
    with source_errors():
        if snapshot_version is None:
            return response(request, await query_requests.run_sync(instance.workpiece_jobs, query, _request=request))
        if workpiece_serial is None or not WeldingQuery.clean_text(workpiece_serial):
            raise ValueError('请选择工件流水号')
        data = await snapshot_requests.run_sync(instance.workpiece_jobs_from_snapshot, query, workpiece_serial,
                                                snapshot_version, detail_page, detail_page_size, _request=request)
        return response(request, data)


@router.get('/equipment/summary', response_model=None, responses={200: {'model': ApiEnvelope[WeldingEquipmentReport]}}, openapi_extra=WELD_REPORT_QUERY)
async def equipment(request: Request):
    return await _page_response(request, 'equipment')


@query_requests.route(router.get('/parts/{part_id}', response_model=None, responses={200: {'model': ApiEnvelope[WeldingPart]}}))
@query_requests.route(router.get('/parts/{part_id}/seams', response_model=None, responses={200: {'model': ApiEnvelope[WeldingPart]}}))
def part(request: Request, part_id: int, page: int = Query(1, ge=1, le=100000), page_size: int = Query(20, ge=1, le=100)):
    with source_errors():
        data = service(request).part(part_id, page, page_size)
    if data is None:
        raise HTTPException(status_code=404, detail='工件不存在')
    return response(request, data)


@query_requests.route(router.get('/parts/{part_id}/seams/export', response_class=Response, responses={200: {'content': {'text/csv': {'schema': {'type': 'string', 'format': 'binary'}}}}}))
def seam_export(request: Request, part_id: int):
    instance = service(request)
    with source_errors(), instance.repository.client.snapshot() as session:
        raw = instance.repository.part(session, part_id)
        if raw is None:
            raise HTTPException(status_code=404, detail='工件不存在')
        rows, total, ambiguous = instance.repository.seams(session, raw, 1, 100001)
    if ambiguous:
        raise HTTPException(status_code=409, detail='工件关联待核实，暂不能导出焊缝')
    if total > 100000:
        raise HTTPException(status_code=422, detail='焊缝超过100,000行，请缩小范围')
    from app.modules.welding.service import mapped_row
    content = csv_bytes(COLUMNS['seams'], [mapped_row(row, 'seams') for row in rows],
                        [('数据来源', '小组立焊接线'), ('工件ID', str(part_id)),
                         ('生成时间', datetime.now(ZoneInfo(instance.settings.weld_db_timezone)).isoformat()),
                         ('工件更新时间', str(raw.get('update_date') or '未记录')), ('单位', '长度m，用时h；状态待核实')])
    return Response(content, media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="welding-seams-{part_id}.csv"'})


@router.get('/export', response_class=Response, responses={200: {'content': {media: {'schema': {'type': 'string', 'format': 'binary'}} for media in ('text/csv', 'text/html', 'application/pdf')}}}, openapi_extra={'parameters': WELD_QUERY_PARAMETERS})
async def export(request: Request, report_type: WeldingExportType, format: Literal['csv', 'html', 'pdf'] = 'csv'):
    query = parse_query(request)
    instance = service(request)
    exporter = WeldingExport(instance.settings, instance, application_state(request).pdf_service)
    with source_errors():
        report = await query_requests.run_sync(exporter.read_report, report_type, query, format, _request=request)
        preparation = query_requests if format == 'csv' or data_only_export(report_type, query) else analysis_requests
        content, media = await preparation.run_sync(exporter.prepare_report, report_type, query, format, report, _request=request)
        if format == 'pdf':
            content, media = await pdf_requests.run_sync(exporter.render_pdf, content, _request=request)
    return Response(content, media_type=media, headers={'Content-Disposition': f'attachment; filename="welding-{report_type}-{query.start}-{query.end}.{format}"'})


@router.post('/analysis', response_model=None, responses={200: {'model': ApiEnvelope[ReportAnalysis]}})
async def analysis(request: Request, payload: WeldingAnalysisRequest):
    instance = service(request)
    with source_errors():
        report = await _read_page(instance, payload.report_type, payload.query, request)
    return response(request, await analysis_requests.run_sync(_analyze, instance, report, payload, _request=request))


@query_requests.route(router.get('/analysis/latest', response_model=None, responses={200: {'model': ApiEnvelope[ReportAnalysis | None]}}))
def latest_analysis(request: Request, data_version: str = Query(pattern=r'^[0-9a-f]{64}$'), report_type: ReportType = 'daily'):
    instance = service(request)
    query = parse_query(request, ignore_version=True)
    return response(request, instance.cached_analysis(data_version, kind=report_type, query=query, historical=True))


def _analyze(instance: WeldingService, report: dict, payload: WeldingAnalysisRequest):
    try:
        return instance.analyze_report(payload.report_type, payload.query, report, payload.data_version, **({'force': True} if payload.force else {}))
    except AnalysisDataVersionMismatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except AnalysisUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'Retry-After': '60'}) from None
    except SqlRequestCancelled:
        raise
