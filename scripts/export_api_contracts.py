"""Export selected API contracts without starting services or opening databases."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from fastapi import FastAPI
from app.api import production_lines, devices, database, configuration
from app.modules.cutting import analysis_routes as analysis
from app.modules.reports import routes as reports
from app.modules.alarms import routes as alarms
from app.modules.automation import routes as automation
from app.modules.cutting import workshop_routes as workshop, leadership_routes as leadership, equipment_routes as equipment, options_routes as options
from app.modules.dispatch import routes as cutting
from app.modules.energy import routes as energy
from app.modules.welding import routes as welding
from app.modules.profile_cutting import routes as profile_cutting
from app.api.auth import status_router
from app.api.access import router as access_router
from app.api.database_monitors import router as database_monitors_router
from app.modules.marking.routes import router as marking_router
from app.modules.project_issues.routes import router as project_issues_router
from app.modules.pdm.routes import router as pdm_statistics_router
from app.modules.pdm.integration_routes import router as pdm_integration_router
from app.modules.dispatch.processing_status_routes import router as processing_status_router


def api_schema() -> dict:
    app = FastAPI(title='Cutting report API contracts', version='1')
    app.include_router(marking_router)
    app.include_router(project_issues_router)
    app.include_router(access_router)
    app.include_router(status_router, prefix='/api/v1/auth')
    app.include_router(database_monitors_router)
    app.include_router(pdm_statistics_router)
    app.include_router(pdm_integration_router)
    app.include_router(processing_status_router)
    app.include_router(profile_cutting.router)
    for router in (production_lines.router, devices.router, workshop.router, cutting.router, cutting.callback_router, alarms.router, alarms.center_router, database.router, automation.router, configuration.router, welding.router, leadership.router, equipment.router, analysis.router, energy.router, reports.router, options.router):
        app.include_router(router)
    return app.openapi()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python scripts/export_api_contracts.py OUTPUT.json')
    target = Path(sys.argv[1])
    target.write_text(json.dumps(api_schema(), ensure_ascii=False, indent=2) + '\n')
