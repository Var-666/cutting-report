"""Register the routers exported by the business modules and shared API."""
from fastapi.applications import FastAPI

from app.api.configuration import router as configuration_router
from app.api.database import router as database_router
from app.modules.cutting.analysis_routes import router as analysis_router
from app.modules.automation.routes import router as automation_router
from app.modules.dispatch.routes import router as cutting_router, callback_router as magic_box_callback_router
from app.modules.cutting.pdm_routes import router as pdm_integration_router
from app.api.downloads import router as downloads_router
from app.api.conditions import router as conditions_router
from app.api.auth import router as auth_router
from app.modules.alarms.routes import router as alarms_router
from app.api.database_monitors import router as database_monitors_router
from app.api.operations import router as operations_router
from app.api.llm_usage import router as llm_usage_router
from app.api.designer import router as designer_router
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
from app.modules.pdm.routes import router as pdm_statistics_router


def register_routes(app: FastAPI) -> None:
    for router in (
        devices_router,
        production_lines_router,
        pdm_statistics_router,
        welding_router,
        profile_cutting_router,
        reports_router,
        auth_router,
        alarms_router,
        database_monitors_router,
        operations_router,
        llm_usage_router,
        options_router,
        database_router,
        configuration_router,
        designer_router,
        leadership_router,
        equipment_router,
        energy_router,
        workshop_router,
        analysis_router,
        automation_router,
        cutting_router,
        magic_box_callback_router,
        pdm_integration_router,
        downloads_router,
        conditions_router,
        requests_router,
        view_router,
    ):
        app.include_router(router)
