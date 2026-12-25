"""Serve a temporary production build with snapshots published by a real worker."""

import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import uvicorn

from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.marking.service import MONTH, SCOPE
from app.modules.pdm.repository import MockPdmRepository
from app.modules.profile_cutting.service import LOT_REPORT, MONTHLY_REPORT
from app.modules.reports.periods import previous_month
from app.runtime.application import build_runtime
from app.worker import WorkerProcess
from tests.marking_source import marking_source
from tests.site import SHANGHAI, Site, isolated_site
from tests.welding_source import welding_source

DAY = date(2026, 8, 18)


@contextmanager
def profile_samples() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ':memory:' AS dbo")
        db.execute(
            "CREATE TABLE dbo.record001 (devicenumber,stime,etime,EquipmentState,KeyCode1,KeyCode2,KeyCode3,"
            "KeyCode4,KeyCode5,KeyCode6,WorkpieceCondition,RawCondition,RawPartCount,RawHoleCount,CutLength,Dou11)"
        )
        start = datetime.combine(DAY, datetime.min.time()).replace(hour=7)
        db.execute("INSERT INTO dbo.record001 (devicenumber,stime,etime,EquipmentState) VALUES (1,?,?,3)",
                   (str(start), str(start + timedelta(hours=1))))
        start += timedelta(hours=2)
        db.executemany(
            "INSERT INTO dbo.record001 (devicenumber,stime,etime,EquipmentState) VALUES (1,?,?,?)",
            ((str(start + timedelta(seconds=i * 2)), str(start + timedelta(seconds=i * 2 + 1.99)),
              (i // 60) % 2) for i in range(10_000)),
        )
        yesterday = DAY - timedelta(days=1)
        db.executemany(
            "INSERT INTO dbo.record001 (devicenumber,stime,KeyCode1,KeyCode2,KeyCode3,KeyCode4,KeyCode5,"
            "KeyCode6,WorkpieceCondition,RawCondition,RawPartCount,RawHoleCount,CutLength,Dou11) "
            "VALUES (1,?,?,?,?,'S01','海星','102',2,?,?,6,3300,1100)",
            [
                (f"{yesterday} 16:00:00", "历史在制", "P1", "prior", 1, 4),
                (f"{yesterday} 17:00:00", "重复上报", "P1", "old", 2, 1),
                (f"{DAY} 09:10:00", "重复上报", "P1", "old", 2, 1),
                (f"{DAY} 09:12:00", "尚未完工", "P1", "active", 1, 3),
                (f"{DAY} 09:15:00", "分段梁 C", "P1", "c", 2, None),
                (f"{DAY} 09:20:00", "分段梁 A", "P1", "a", 1, 3),
                (f"{DAY} 09:30:00", "分段梁 A", "P2", "a", 2, 3),
                (f"{yesterday} 17:10:00", "分段梁 B", "P1", "b", 1, 2),
                (f"{DAY} 09:40:00", "分段梁 B", "P2", "b", 2, 2),
            ],
        )
        yield db


def publish_shift(site: Site, feature: str) -> None:
    runtime = build_runtime(site.deployment, role="worker")
    worker = WorkerProcess(runtime)
    now = datetime.now(SHANGHAI)
    try:
        worker.start()
        with worker.scope(), runtime.configuration_runtime.operation():
            context = runtime.database_runtime.current_context
            marking = context.shared_reports.get(SCOPE)
            if marking:
                for offset in range(12):
                    start = previous_month(now.date(), offset)
                    end = previous_month(start, -1) - timedelta(days=1)
                    marking.refresh_summary(MONTH, {"start": start.isoformat(), "end": end.isoformat()})
            lines = context.lines
            if "profile-cutting" in lines:
                provider = lines["profile-cutting"].report_provider
                client = context.database_sources.client("profile-cutting-production")
                with profile_samples() as db:
                    if feature == "home":
                        db.execute(
                            "INSERT INTO dbo.record001 (devicenumber,stime,KeyCode3,RawCondition) VALUES (1,?,'today',1)",
                            (str(now.date() - timedelta(days=1)) + " 23:30:00",),
                        )
                        db.execute(
                            "INSERT INTO dbo.record001 (devicenumber,stime,KeyCode2,KeyCode3,WorkpieceCondition,"
                            "RawCondition,RawPartCount,RawHoleCount,CutLength,Dou11) VALUES (1,?,'P1','today',2,2,1,2,5500,5500)",
                            (str(now.date()) + " 00:00:00",),
                        )

                    def read(sql: str, parameters: tuple[date, ...]) -> list[dict]:
                        return [dict(row) for row in db.execute(sql, tuple(item.isoformat() for item in parameters))]

                    with patch.object(client, "fetch_all", read):
                        provider.refresh_summary(LOT_REPORT, {"start": DAY, "end": DAY})
                        for task, _ in provider.refresh_plan():
                            if task["report_type"] == MONTHLY_REPORT:
                                provider.refresh_summary(MONTHLY_REPORT, task["query"])
            for line in ("Cutter01", "Cutter02", "Cutter03"):
                lines[line].cutting().report_provider.refresh_summary(
                    "leadership", {"report_month": now.date().replace(day=1)}
                )
            cutter = lines["Cutter01"].cutting()
            if feature == "calendar":
                cutter.report_provider.refresh_summary("energy:month", {"report_month": now.date()})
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
        profile = DatabaseSourceConfig(
            id="profile-cutting-production", engine="sqlserver", name="型材库", host="profile.invalid",
            enabled=False,  # 旧配置中的停用标记不能阻止完整型材库自动取数。
            port=1433, database="sc_ODS_xingcai", username="reader", password="test-only",
        ) if feature in ("profile", "home") else None
        with (
            welding_source(counters=True) as source,
            (workshop_model() if feature == "cutting" else nullcontext()) as model_port,
            (marking_source(datetime.now(SHANGHAI).date()) if feature in ("marking", "home") else nullcontext()) as marking,
            isolated_site(root, source, model_port=model_port, profile=profile) as site,
        ):
            if marking:
                site.deployment = replace(site.deployment, marking_api_base_url=marking.url)
            site.account("browser-admin", "admin")
            site.account("browser-worker")
            seed = MockPdmRepository()
            PostgresPdmCatalogRepository(site.settings, site.db).publish(
                "browser", 1, "b" * 64, seed.projects, seed.catalogs, seed.files,
            )
            publish_shift(site, feature)
            uvicorn.run(create_app(site.deployment), host="127.0.0.1", port=port)


if __name__ == "__main__":
    serve(int(sys.argv[1]), *sys.argv[2:])
