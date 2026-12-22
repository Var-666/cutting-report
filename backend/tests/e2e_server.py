"""Serve a temporary production build with snapshots published by a real worker."""

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn

from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.main import create_app
from app.modules.pdm.repository import MockPdmRepository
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
            cutter.report_provider.refresh_summary("workshop:source", {"start": DAY - timedelta(days=1), "end": DAY})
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


class WorkshopModel(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/chat/completions":
            self.send_error(404)
            return
        self.rfile.read(int(self.headers["Content-Length"]))
        brief = dict(
            headline="车间任务核对",
            summary="请按工程号核对车间任务明细。",
            key_metric_ids=[], findings=[], actions=[],
        )
        message = {"content": json.dumps(brief)}
        body = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def workshop_model() -> Iterator[int]:
    with ThreadingHTTPServer(("127.0.0.1", 0), WorkshopModel) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def serve(port: int, feature: str = "") -> None:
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
        with (
            welding_source(counters=True) as source,
            (workshop_model() if feature == "cutting" else nullcontext()) as model_port,
            isolated_site(root, source, model_port=model_port) as site,
        ):
            site.account("browser-admin", "admin")
            seed = MockPdmRepository()
            PostgresPdmCatalogRepository(site.settings, site.db).publish(
                "browser", 1, "b" * 64, seed.projects, seed.catalogs, seed.files,
            )
            publish_shift(site)
            uvicorn.run(create_app(site.deployment), host="127.0.0.1", port=port)


if __name__ == "__main__":
    serve(int(sys.argv[1]), *sys.argv[2:])
