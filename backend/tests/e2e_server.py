"""Serve a temporary production build with snapshots published by a real worker."""

import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from app.main import create_app
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.site import SHANGHAI, Site, isolated_site
from tests.welding_source import welding_source

DAY = date(2026, 8, 18)


def publish_shift(site: Site) -> None:
    runtime = build_runtime(site.deployment, role="worker")
    worker = WorkerProcess(runtime)
    now = datetime.now(SHANGHAI)
    try:
        worker.start()
        with worker.scope(), runtime.configuration_runtime.operation():
            lines = runtime.database_runtime.current_context.lines
            for line in ("Cutter01", "Cutter02", "Cutter03"):
                lines[line].cutting().report_provider.refresh_summary(
                    "leadership", {"report_month": now.date().replace(day=1)}
                )
            cutter = lines["Cutter01"].cutting()
            for day in {now.date(), DAY, DAY - timedelta(days=1), DAY.replace(year=2025)}:
                cutter.report_provider.refresh_summary("workshop:source", {"start": day, "end": day})
            for kind in ("leadership-range", "energy:range"):
                cutter.report_provider.refresh_summary(kind, {"start": DAY, "end": DAY})

            welding = lines["welding"].report_provider
            for task, _ in welding.refresh_plan():
                if task["report_type"] in ("dashboard", "page:daily", "page:monthly"):
                    welding.refresh_summary(task["report_type"], task["query"])
            welding.refresh_summary("page:workpieces", {"start": DAY, "end": DAY, "page_size": 10})
            welding.refresh_summary("page:daily-wait", {"start": DAY, "end": DAY})

            alarm = dict(
                machine_no="Cutter01",
                start_time=(now - timedelta(minutes=2)).isoformat(),
                alarm_class="设备故障",
            )
            cutter.alarm_repository.ingest(
                [
                    dict(alarm, alarm_info_id=1, alarm_code="E2E-OPEN", alarm_desc="气压不足"),
                    dict(
                        alarm,
                        alarm_info_id=2,
                        alarm_code="E2E-CLOSED",
                        alarm_desc="水温过高",
                        remove_time=(now - timedelta(minutes=1)).isoformat(),
                    ),
                ],
                now=now,
                cursor=2,
                debounce_minutes=10,
            )
    finally:
        try:
            worker.stop()
        finally:
            runtime.close()


def serve(port: int) -> None:
    with TemporaryDirectory(prefix="cutting-web-") as directory:
        root = Path(directory)
        subprocess.run(
            [
                "pnpm",
                "--dir",
                "frontend",
                "exec",
                "vite",
                "build",
                "--outDir",
                str(root / "frontend" / "dist"),
            ],
            check=True,
        )
        with welding_source(counters=True) as source, isolated_site(root, source) as site:
            site.account("browser-admin", "admin")
            publish_shift(site)
            uvicorn.run(create_app(site.deployment), host="127.0.0.1", port=port)


if __name__ == "__main__":
    serve(int(sys.argv[1]))
