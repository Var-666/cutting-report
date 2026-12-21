"""Persist source counters at shift boundaries for the production report."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from app.modules.reports.snapshot_repository import SHIFT_COUNTER, ReportKey, ReportSnapshot, fingerprint
from app.modules.welding.service import number

if TYPE_CHECKING:
    from app.modules.reports.closing_comparison import Window
    from app.modules.welding.service import WeldingService
    from app.runtime.production_lines import BackgroundSchedule

BOUNDARY_GRACE = timedelta(seconds=10)
MIDNIGHT_GRACE = timedelta(minutes=5)
DAY_START = time(7)
NIGHT_START = time(17)


def _key(service: WeldingService, stamp: datetime, closing: bool) -> ReportKey:
    local = stamp.astimezone(ZoneInfo(service.settings.weld_db_timezone))
    return ReportKey(service.settings.device_id, SHIFT_COUNTER, local.date().isoformat(),
                     local.date().isoformat(), {'at': local.isoformat(), 'closing': closing},
                     service.source_identity())


def schedule_shift_readings(scheduler: BackgroundSchedule, service: WeldingService, now: datetime) -> None:
    local = now.astimezone(ZoneInfo(service.settings.weld_db_timezone))
    boundaries = [(datetime.combine(now.date(), boundary, now.tzinfo), False)
                  for boundary in (DAY_START, NIGHT_START)]
    boundaries.append((datetime.combine(local.date(), time.min, local.tzinfo), True))
    for boundary, closing in boundaries:
        grace = MIDNIGHT_GRACE if closing else BOUNDARY_GRACE
        if timedelta(0) <= now - boundary <= grace:
            key = _key(service, boundary, closing)
            scheduler.enqueue_once('welding_shift_counter', service.settings.device_id, {
                'at': boundary.isoformat(), 'closing': closing,
                'source_fingerprint': service.settings.source_fingerprint,
                'scope': key.source_fingerprint,
            }, key=f'welding_shift_counter:{key.line_id}:{key.source_fingerprint}:{key.query_fingerprint}')


def capture_shift_reading(service: WeldingService, stamp: datetime, *, closing: bool) -> None:
    snapshots = service.snapshot_service
    if snapshots is None:
        return
    zone = ZoneInfo(service.settings.weld_db_timezone)
    local = stamp.astimezone(zone)
    day = local.date() - timedelta(days=int(closing))
    grace = MIDNIGHT_GRACE if closing else BOUNDARY_GRACE
    key = _key(service, stamp, closing)
    if not timedelta(0) <= datetime.now(zone) - local <= grace or snapshots.repository.get(key) is not None:
        return
    with service.repository.client.snapshot() as session:
        readings = service.repository.daily_power(session, day, None)
    observed = datetime.now(zone)
    if observed - local > grace:
        return
    counters = {}
    for device, reading in readings.items():
        seconds = number(reading.get('dTime'))
        try:
            updated = datetime.strptime(reading.get('strUpdateTime') or '', '%Y-%m-%d %H:%M:%S').replace(tzinfo=zone)
        except ValueError:
            continue
        if updated.date() == day and updated <= local and seconds is not None and 0 <= seconds <= 86400:
            counters[str(device)] = {'seconds': float(seconds), 'updated_at': updated.isoformat()}
    payload = {'counters': counters, 'captured_at': observed.isoformat()}
    persisted_at = observed.astimezone(timezone.utc)
    snapshots.repository.save(ReportSnapshot(key, payload, fingerprint(payload), local, persisted_at,
                                             persisted_at + timedelta(days=30)))


def is_shift_window(window: Window) -> bool:
    start, end = window
    return (start.time(), end.time(), (end.date() - start.date()).days) in {
        (DAY_START, NIGHT_START, 0), (NIGHT_START, DAY_START, 1),
    }


def waiting_for_shift_reading(window: Window, now: datetime) -> bool:
    """Allow the Consumer to capture the ending counter before a production report starts."""
    return is_shift_window(window) and timedelta(0) <= now - window[1] <= BOUNDARY_GRACE


def shift_running_seconds(service: WeldingService, window: Window) -> dict[int, Decimal] | None:
    snapshots = service.snapshot_service
    start, end = window
    if snapshots is None or not is_shift_window(window):
        return None
    zone = ZoneInfo(service.settings.weld_db_timezone)
    local_start, local_end = start.astimezone(zone), end.astimezone(zone)
    midnight = datetime.combine(local_start.date() + timedelta(days=1), time.min, zone)
    intervals = [(local_start, midnight), (midnight, local_end)] if midnight < local_end else [(local_start, local_end)]
    counters = []
    devices = set(service.repository.device_nos)
    for begin, finish in intervals:
        closing = finish.time() == time.min
        last = snapshots.repository.get(_key(service, finish, closing))
        first = snapshots.repository.get(_key(service, begin, False)) if begin.time() != time.min else None
        if last is None or (begin.time() != time.min and first is None):
            return None
        end_values = last.payload['counters']
        start_values = first.payload['counters'] if first else None
        devices.update(map(int, end_values))
        if start_values is not None:
            devices.update(map(int, start_values))
        counters.append((start_values, end_values))
    totals = dict.fromkeys(devices, Decimal(0))
    for start_values, end_values in counters:
        for device in totals:
            key = str(device)
            if key not in end_values or (start_values is not None and key not in start_values):
                return None
            began = Decimal(str(start_values[key]['seconds'])) if start_values is not None else Decimal(0)
            ended = Decimal(str(end_values[key]['seconds']))
            if ended < began:
                return None
            totals[device] += ended - began
    return totals or None
