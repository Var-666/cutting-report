from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from threading import Barrier

import pytest

from app.database.unit_of_work import UnitOfWork
from app.models.domain import WorkshopRecord
from app.modules.cutting.confirmations import ConfirmationRepository
from app.modules.cutting.workshop_errors import ConfirmationConflictError
from app.modules.cutting.workshop_repository import WorkshopReportRepository
from tests.site import Site

NOW = "2026-10-08T10:00:00+08:00"
DAY = "2026-10-08"


def job(seconds: int) -> WorkshopRecord:
    return WorkshopRecord(
        "30632",
        "P08",
        "S1",
        "A",
        "NC",
        Decimal(8),
        None,
        Decimal(seconds),
        production_date=date.fromisoformat(DAY),
    )


def test_updated_work_time_rejects_stale_claim_and_keeps_existing_owner(site: Site) -> None:
    worker = site.account("operator")
    reports = WorkshopReportRepository(site.db, scope_machine_no="Cutter01")
    claims = ConfirmationRepository(site.db, scope_machine_no="Cutter01")

    def sync(seconds: int) -> str:
        report = reports.sync_daily_report(
            report_date=DAY, records=[job(seconds)], user=worker, source_mode="sqlserver", now=NOW
        )
        return report["report_id"]

    report_id = sync(80)
    sync(90)
    with pytest.raises(ConfirmationConflictError):
        claims.confirm_task(task_id="30632", user=worker, report_id=report_id, snapshot_revision=1, now=NOW)
    assert claims.list_confirmation_audits() == []
    claims.confirm_task(task_id="30632", user=worker, report_id=report_id, snapshot_revision=2, now=NOW)
    assert sync(120) == report_id
    _, rows = reports.get_daily_report_records(DAY)
    assert [(r.task_id, r.work_time, r.snapshot_revision) for r in rows] == [("30632", 120, 3)]
    assert claims.get_confirmations(["30632"])["30632"]["worker_id"] == worker["user_id"]
    assert len(claims.list_confirmation_audits()) == 1


def test_two_workers_cannot_both_claim_one_machine_task(site: Site) -> None:
    workers = [site.account(name) for name in ("wei", "lin")]
    claims = ConfirmationRepository(site.db, scope_machine_no="Cutter01")
    gate = Barrier(2, timeout=5)

    def claim(worker: dict) -> str | None:
        gate.wait()
        try:
            claims.confirm_task(task_id="47", user=worker, now=NOW)
        except ConfirmationConflictError:
            return None
        return worker["user_id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [uid for uid in pool.map(claim, workers) if uid]
    assert winners == [claims.get_confirmations(["47"])["47"]["worker_id"]]
    assert len(claims.list_confirmation_audits()) == 1
    other = ConfirmationRepository(site.db, scope_machine_no="Cutter02")
    loser = next(w for w in workers if w["user_id"] != winners[0])
    other.confirm_task(task_id="47", user=loser, now=NOW)
    assert other.get_confirmations(["47"])["47"]["worker_id"] == loser["user_id"]


def test_conflict_rolls_back_new_report_and_previous_claim_in_same_transaction(site: Site) -> None:
    first, second = site.account("first"), site.account("second")
    claims = ConfirmationRepository(site.db, scope_machine_no="Cutter01")
    claims.confirm_task(task_id="busy", user=first, now=NOW)
    with pytest.raises(ConfirmationConflictError), UnitOfWork(site.db, scope_machine_no="Cutter01") as uow:
        uow.workshop.sync_daily_report(
            report_date=DAY, records=[job(80)], user=second, source_mode="demo", now=NOW
        )
        uow.confirmations.confirm_task(task_id="30632", user=second, now=NOW)
        uow.confirmations.confirm_task(task_id="busy", user=second, now=NOW)
    reports = WorkshopReportRepository(site.db, scope_machine_no="Cutter01")
    assert reports.get_daily_report(DAY) is None
    assert list(claims.get_confirmations(["30632", "busy"])) == ["busy"]
    assert claims.list_confirmation_audits(task_id="30632") == []


def test_reassignment_moves_the_personal_task_and_records_both_identities(site: Site) -> None:
    admin = site.account("manager", "admin")
    first, second = site.account("wei"), site.account("lin")
    reports = WorkshopReportRepository(site.db, scope_machine_no="Cutter01")
    claims = ConfirmationRepository(site.db, scope_machine_no="Cutter01")
    report = reports.sync_daily_report(
        report_date=DAY, records=[job(120)], user=admin, source_mode="demo", now=NOW
    )
    claims.confirm_task(task_id="30632", report_id=report["report_id"], user=first, now=NOW)

    def personal(worker):
        rows, _ = claims.list_worker_tasks(
            worker_id=worker["user_id"], start_date=DAY, end_date=DAY, page=1, page_size=10
        )
        return [row["task_id"] for row in rows]

    with pytest.raises(ValueError):
        claims.correct_confirmation(
            task_id="30632", admin=admin, new_worker_id=admin["user_id"], reason="误选", now=NOW
        )
    assert personal(first) == ["30632"]
    claims.correct_confirmation(
        task_id="30632", admin=admin, new_worker_id=second["user_id"], reason="班组复核", now=NOW
    )
    assert personal(first) == [] and personal(second) == ["30632"]
    audits = claims.list_confirmation_audits(task_id="30632")
    (correction,) = [row for row in audits if row["action"] == "admin_reassign"]
    assert (correction["previous_worker_id"], correction["new_worker_id"]) == (
        first["user_id"],
        second["user_id"],
    )
    assert (correction["operated_by_id"], correction["reason"]) == (admin["user_id"], "班组复核")


def test_sync_keeps_absent_tasks_and_does_not_invalidate_claim_for_ship_backfill(site: Site) -> None:
    worker = site.account("operator")
    reports = WorkshopReportRepository(site.db, scope_machine_no="Cutter01")

    def sync(records):
        reports.sync_daily_report(
            report_date=DAY, records=records, user=worker, source_mode="sqlserver", now=NOW
        )

    sync([replace(job(120), ship_no=None), replace(job(60), task_id="47")])
    sync([job(120)])
    _, rows = reports.get_daily_report_records(DAY)
    assert {r.task_id: (r.ship_no, r.snapshot_revision) for r in rows} == {
        "30632": ("S1", 1),
        "47": ("S1", 1),
    }


def test_public_batch_rejects_all_tasks_when_one_has_a_stale_revision(site: Site) -> None:
    worker = site.account("lin")
    reports = WorkshopReportRepository(site.db, scope_machine_no="Cutter01")
    claims = ConfirmationRepository(site.db, scope_machine_no="Cutter01")
    report = reports.sync_daily_report(
        report_date=DAY,
        records=[job(120), replace(job(60), task_id="47")],
        user=worker,
        source_mode="demo",
        now=NOW,
    )
    reports.sync_daily_report(
        report_date=DAY, records=[replace(job(90), task_id="47")], user=worker, source_mode="demo", now=NOW
    )
    with pytest.raises(ConfirmationConflictError):
        claims.confirm_tasks(
            task_ids=["30632", "47"],
            user=worker,
            now=NOW,
            report_id=report["report_id"],
            snapshot_revisions={"30632": 1, "47": 1},
        )
    assert claims.get_confirmations(["30632", "47"]) == {}
    assert claims.list_confirmation_audits() == []
