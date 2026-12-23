"""Register the routers exported by the business modules and shared API."""
from fastapi import FastAPI

from app.api.configuration import router as configuration_router
from app.api.database import router as database_router
from app.modules.cutting.analysis_routes import router as analysis_router
from app.modules.automation.routes import router as automation_router
from app.modules.dispatch.routes import router as cutting_router, callback_router as magic_box_callback_router
from app.modules.pdm.integration_routes import router as pdm_integration_router
from app.modules.dispatch.processing_status_routes import router as processing_status_router
from app.api.auth import router as auth_router
from app.api.access import router as access_router
from app.modules.alarms.routes import router as alarms_router, center_router as alarms_center_router
from app.api.database_monitors import router as database_monitors_router
from app.api.llm_usage import router as llm_usage_router
from app.modules.cutting.equipment_routes import router as equipment_router
from app.modules.energy.routes import router as energy_router
from app.modules.cutting.leadership_routes import router as leadership_router
from app.modules.cutting.options_routes import router as options_router
from app.modules.reports.routes import router as reports_router
from app.modules.reports.routes import view_router
from app.api.requests import router as requests_router
from app.modules.cutting.workshop_routes import router as workshop_router
from app.api.devices import router as devices_router
from app.modules.welding.routes import router as welding_router
from app.api.production_lines import router as production_lines_router
from app.modules.profile_cutting.routes import router as profile_cutting_router
from app.modules.marking.routes import router as marking_router
from app.modules.project_issues.routes import router as project_issues_router
from app.modules.pdm.routes import router as pdm_statistics_router


def register_routes(app: FastAPI) -> None:
    for router in (
        marking_router,
        project_issues_router,
        devices_router,
        production_lines_router,
        pdm_statistics_router,
        welding_router,
        profile_cutting_router,
        reports_router,
        auth_router,
        access_router,
        alarms_router,
        alarms_center_router,
        database_monitors_router,
        llm_usage_router,
        options_router,
        database_router,
        configuration_router,
        leadership_router,
        equipment_router,
        energy_router,
        workshop_router,
        analysis_router,
        automation_router,
        cutting_router,
        magic_box_callback_router,
        pdm_integration_router,
        processing_status_router,
        requests_router,
        view_router,
    ):
        app.include_router(router)
