from datetime import datetime, timedelta

from app.modules.reports.snapshot_repository import (
    SHIFT_COUNTER,
    ReportKey,
    ReportSnapshot,
    fingerprint,
)
from app.modules.welding.service import WeldingService
from app.modules.welding.shift_readings import shift_running_seconds
from tests.site import SHANGHAI


def test_night_shift_requires_midnight_closing_from_same_source_and_keeps_first_sample(
    welding: WeldingService,
) -> None:
    midnight = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    start = midnight - timedelta(hours=7)
    end = midnight + timedelta(hours=7)
    readings = welding.snapshot_service.repository

    def record(at: datetime, seconds: int, identity: str) -> None:
        day = at.date().isoformat()
        key = ReportKey(
            "welding",
            SHIFT_COUNTER,
            day,
            day,
            {"at": at.isoformat(), "closing": at == midnight},
            identity,
        )
        data = {"counters": {"0": {"seconds": seconds}, "1": {"seconds": 0}}}
        readings.save(ReportSnapshot(key, data, fingerprint(data), at, at, at + timedelta(days=30)))

    identity = welding.source_identity()
    record(start, 18000, identity)
    record(end, 3600, identity)
    record(midnight, 33000, "retired-source")
    assert shift_running_seconds(welding, (start, end)) is None

    record(midnight, 25200, identity)
    record(midnight, 26000, identity)
    assert shift_running_seconds(welding, (start, end)) == {0: 10800, 1: 0}
