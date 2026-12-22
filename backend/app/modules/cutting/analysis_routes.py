from __future__ import annotations

import logging
import re
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.route_policy import scoped_route
from app.core.sql_capacity import SqlCapacityError
from app.api.workloads import analysis_requests
from app.api.devices import device_state
from app.api.auth import require_admin
from app.api.permissions import check_report_type
from app.database.sqlserver import SqlServerConfigurationError
from app.models.domain import to_primitive
from app.models.contracts import ApiEnvelope
from app.models.report_contracts import ReportAnalysis, AnalysisVersion
from app.modules.cutting.analysis.inputs import (
    ANALYSIS_DATA_VERSION_PATTERN, AnalysisRequest, analyze_equipment, analyze_leadership, analyze_workshop,
)
from app.modules.cutting.range_reports import validate_task_range
from app.modules.reports.periods import validate_monthly_range, validate_report_range
from app.modules.reports.reads import SNAPSHOT_ERRORS, snapshot_http_error
from app.modules.reports.analysis.execution import AnalysisDataVersionMismatch, AnalysisUnavailableError
from app.core.request_cancellation import SqlRequestCancelled
from app.modules.reports.analysis.execution import analysis_operation
from app.modules.reports.analysis.llm import analysis_error_message
from app.core.report_deadline import ReportOperationTimeout


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.api.analysis')
router = APIRouter(
    route_class=scoped_route('line', line_types=('cutting',)),
    prefix="/api/v1/analysis",
    tags=["report-analysis"],
    dependencies=[Depends(require_admin), Depends(device_state)],
)


@router.get("/latest", response_model=None, responses={200: {"model": ApiEnvelope[ReportAnalysis | None]}})
def get_latest_analysis(
    report_type: Literal["leadership", "workshop", "equipment"],
    report_date: date,
    request: Request,
) -> dict:
    check_report_type(request, report_type)
    analysis = device_state(request).report_analysis_service.latest_default_analysis(report_type, report_date)
    return {
        "success": True,
        "data": to_primitive(analysis),
        "request_id": request.state.request_id,
    }


@router.get("/version", response_model=None, responses={200: {"model": ApiEnvelope[AnalysisVersion | None]}})
def get_analysis_version(
    report_type: Literal["leadership", "workshop", "equipment"],
    report_date: date,
    request: Request,
) -> dict:
    check_report_type(request, report_type)
    lookup_date = (
        report_date.strftime("%Y-%m")
        if report_type == "leadership"
        else report_date.isoformat()
    )
    version = device_state(request).metadata.get_analysis_source_version(
        report_type=report_type,
        report_date=lookup_date,
    )
    if version is not None and not re.fullmatch(
        ANALYSIS_DATA_VERSION_PATTERN, version["data_version"]
    ):
        version = None
    return {
        "success": True,
        "data": version,
        "request_id": request.state.request_id,
    }


@analysis_requests.route(router.post("", response_model=None, responses={200: {"model": ApiEnvelope[ReportAnalysis]}}))
def analyze_report(payload: AnalysisRequest, request: Request) -> dict:
    check_report_type(request, payload.report_type)
    settings = device_state(request).report_analysis_service.settings
    try:
        with analysis_operation(settings, payload.report_type, payload.report_date.isoformat(),
                                request_id=request.state.request_id):
            return _analyze_report(payload, request)
    except ReportOperationTimeout as exc:
        raise HTTPException(status_code=503, detail=analysis_error_message(exc), headers={'Retry-After': '60'}) from exc


def _analyze_report(payload: AnalysisRequest, request: Request) -> dict:
    try:
        if (payload.period_start is None) != (payload.period_end is None):
            raise HTTPException(status_code=422, detail="开始日期和结束日期必须同时提供。")
        if (payload.summary_period_start is None) != (payload.summary_period_end is None):
            raise HTTPException(status_code=422, detail="汇总开始日期和结束日期必须同时提供。")
        if (
            payload.summary_period_start is not None
            and payload.summary_period_end is not None
            and payload.summary_period_end < payload.summary_period_start
        ):
            raise HTTPException(status_code=422, detail="汇总结束日期不能早于开始日期。")
        if payload.period_start is not None and payload.period_end is not None:
            validate = validate_task_range if payload.report_type == 'equipment' else validate_report_range
            validate(payload.period_start, payload.period_end)
        if payload.report_type == 'equipment':
            validate_monthly_range(*payload.summary_period())
        runtime = device_state(request)
        service = runtime.report_analysis_service
        workshop_filters = payload.workshop_scope.model_dump(exclude_defaults=True) if payload.workshop_scope else {}
        if workshop_filters and (payload.report_type != 'workshop' or payload.period_start is None or payload.period_end is None):
            raise HTTPException(status_code=422, detail='车间筛选必须与车间报表的起止日期一起提供。')
        provider = runtime.report_provider if runtime.report_provider.snapshot_service is not None else None
        if not runtime.settings.llm_enabled:
            analysis = service.latest_default_analysis(payload.report_type, payload.report_date) if payload.is_default_view() else None
            if analysis is None or (payload.data_version and payload.data_version != analysis.data_version):
                raise AnalysisUnavailableError('大模型智能分析未启用，请先完成配置。')
        elif payload.report_type == "leadership":
            analysis = analyze_leadership(payload, service, runtime.leadership_report_service, runtime.range_report_service, provider)
        elif payload.report_type == "workshop":
            analysis = analyze_workshop(
                payload, service, runtime.workshop, runtime.query_service, runtime.range_report_service, workshop_filters, provider,
            )
            if analysis is None:
                raise HTTPException(status_code=404, detail="当日车间报表尚未生成。")
        else:
            analysis = analyze_equipment(
                payload, service, runtime.query_service, runtime.energy_period_service, runtime.range_report_service, provider,
            )
    except (HTTPException, SqlRequestCancelled, SqlCapacityError, ReportOperationTimeout):
        raise
    except SNAPSHOT_ERRORS as exc:
        raise snapshot_http_error(exc) from None
    except AnalysisDataVersionMismatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AnalysisUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={'Retry-After': '60'}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SqlServerConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("report analysis failed")
        raise HTTPException(status_code=500, detail="智能分析生成失败。") from exc

    return {
        "success": True,
        "data": to_primitive(analysis),
        "request_id": request.state.request_id,
    }
