from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from app.database.postgres import PostgresDatabase
from app.modules.welding.service import WeldingService
from app.runtime.application import build_runtime
from app.modules.automation.delivery_repository import DeliveryRepository
from app.modules.automation.repository import AutomationRepository
from app.modules.reports.repository import MetadataRepository, ReportJobSpec
from tests.site import Site, isolated_site
from tests.welding_source import welding_source


@pytest.fixture
def maintenance(site: Site) -> Iterator[PostgresDatabase]:
    owner = replace(
        site.settings, postgres_user="cutting_migrator", postgres_password="p5-migrator-test-only"
    )
    with PostgresDatabase(owner) as database:
        yield database


@pytest.fixture
def welding(tmp_path: Path) -> Iterator[WeldingService]:
    with welding_source() as source, isolated_site(tmp_path, source) as site:
        runtime = build_runtime(site.deployment, role="worker")
        try:
            with runtime.configuration_runtime.operation():
                yield runtime.database_runtime.current_context.lines["welding"].service
        finally:
            runtime.close()


@pytest.fixture
def outbox(site: Site) -> DeliveryRepository:
    NOW = "2026-10-09T08:00:00+08:00"
    DAY = "2026-10-08"
    RECIPIENTS = ["accepted@example.org", "busy@example.org", "invalid@example.org"]
    schedules = AutomationRepository(site.db)
    schedule = schedules.create_schedule(
        dict(
            name="早班日报",
            report_type="workshop",
            frequency="daily",
            run_time="08:00",
            report_period="yesterday",
            recipients=RECIPIENTS,
            subject_template="日报",
            chart_type="bar",
            attach_report=True,
            max_attempts=3,
            enabled=True,
            next_run_at=NOW,
            device_id="Cutter01",
        ),
        user=site.account("scheduler", "admin"),
        now=NOW,
    )
    run = schedules.reserve_run(
        schedule,
        scheduled_for=NOW,
        report_date=DAY,
        trigger_type="scheduled",
        now=NOW,
        next_run_at="2026-10-10T08:00:00+08:00",
    )
    reports = MetadataRepository(site.db, device_id="Cutter01")
    reports.create_job(
        ReportJobSpec(
            report_date=DAY,
            project_code=None,
            ship_no=None,
        ),
        report_id="daily",
        request_id="request",
        created_at=NOW,
    )
    schedules.attach_report(run["run_id"], "daily", now=NOW)
    reports.save_report(
        report_id="daily",
        filename="daily.pdf",
        relative_path="daily.pdf",
        file_size=128,
        sha256="a" * 64,
        task_count=3,
        generated_at=NOW,
        system_version="1",
    )
    schedules.deliveries.enqueue_delivery("daily", subject="日报", now=NOW)
    return schedules.deliveries
