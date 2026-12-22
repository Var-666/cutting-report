from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import PureWindowsPath
from typing import Callable

from app.core.report_deadline import ReportOperationTimeout, operation_deadline
from app.core.sql_capacity import SqlCapacityError
from app.modules.dispatch.contracts import PdmProcessingError, PdmProcessingStatus, PdmProcessingStatusItem
from app.modules.dispatch.repository import DispatchRepository, MACHINE_CLOCK_TOLERANCE
from app.services.file_download_service import download_filename
from app.modules.dispatch.magic_box import (
    MagicBoxClient, MagicBoxConfig, MagicBoxConfigProvider, MagicBoxConfigurationError,
    MagicBoxError, MagicBoxHistoryIncomplete, MagicBoxTimeout,
)


def _local_time(value: object, now: datetime) -> datetime:
    if not isinstance(value, str) or ' ' not in value and 'T' not in value:
        raise ValueError('Invalid history timestamp')
    timestamp = datetime.fromisoformat(value)
    return timestamp.astimezone(now.tzinfo) if timestamp.tzinfo else timestamp.replace(tzinfo=now.tzinfo)


def query_processing_status(
    file_names: list[str], *, dispatches: DispatchRepository,
    magic_config: MagicBoxConfigProvider | None, client_factory: Callable[[MagicBoxConfig], MagicBoxClient],
    now: datetime, timeout: float,
) -> list[PdmProcessingStatusItem]:
    statuses: dict[str, PdmProcessingStatus] = dict.fromkeys((name.lower() for name in file_names), 0)
    errors: dict[str, PdmProcessingError] = {}
    by_machine: dict[str, dict[str, datetime]] = defaultdict(dict)
    for row in dispatches.processing_candidates(list(statuses)):
        try:
            name = (row['filename'] or download_filename(row['document_no'], row['version'], row['relative_path'])).lower()
        except ValueError:
            name = row['document_no'].lower()
            if name in statuses:
                errors[name] = 'HISTORY_INCOMPLETE'
            continue
        if name not in statuses:
            continue
        if row['processing_finished_at']:
            statuses[name] = 3
            continue
        if not row['sent_at']:
            errors[name] = 'DISPATCH_UNCONFIRMED'
            continue
        try:
            sent_at = _local_time(row['sent_at'], now)
        except ValueError:
            errors[name] = 'HISTORY_INCOMPLETE'
            continue
        if sent_at > now:
            errors[name] = 'HISTORY_INCOMPLETE'
            continue
        machine = by_machine[row['machine_ip']]
        machine[name] = min(machine.get(name, sent_at), sent_at)

    pending_history = {}
    for machine_ip, names in by_machine.items():
        pending = {name: sent_at for name, sent_at in names.items() if statuses[name] != 3}
        if pending:
            pending_history[machine_ip] = pending
    if pending_history:
        with operation_deadline(timeout):
            _query_history(pending_history, statuses, errors, magic_config, client_factory, now)

    results = []
    for name in file_names:
        status = statuses[name.lower()]
        error = errors.get(name.lower())
        if error and status != 3:
            results.append(PdmProcessingStatusItem(file_name=name, status=None, error=error))
        else:
            results.append(PdmProcessingStatusItem(file_name=name, status=status))
    return results


def _query_history(
    by_machine: dict[str, dict[str, datetime]], statuses: dict[str, PdmProcessingStatus],
    errors: dict[str, PdmProcessingError], magic_config: MagicBoxConfigProvider | None,
    client_factory: Callable[[MagicBoxConfig], MagicBoxClient], now: datetime,
) -> None:
    try:
        if magic_config is None:
            raise MagicBoxConfigurationError('Magic Box is unavailable')
        client = client_factory(magic_config.get())
        client.sync_time()
    except (MagicBoxTimeout, ReportOperationTimeout):
        for names in by_machine.values():
            errors.update(dict.fromkeys(names, 'MAGIC_BOX_TIMEOUT'))
        return
    except (MagicBoxError, SqlCapacityError):
        for names in by_machine.values():
            errors.update(dict.fromkeys(names, 'MAGIC_BOX_UNAVAILABLE'))
        return

    today = now.date()
    # The vendor history window is at most two months. Keep negative evidence within that window.
    earliest = today - timedelta(days=59)
    # The field sample omitted starts on endDate. Request the following date and filter locally.
    end_date = today + timedelta(days=1)
    for machine_ip, names in by_machine.items():
        try:
            start_date = max(earliest, min(names.values()).date())
            history = client.machine_history(machine_ip, start_date, end_date)
        except (MagicBoxTimeout, ReportOperationTimeout):
            errors.update(dict.fromkeys(names, 'MAGIC_BOX_TIMEOUT'))
            continue
        except MagicBoxHistoryIncomplete:
            errors.update(dict.fromkeys(names, 'HISTORY_INCOMPLETE'))
            continue
        except MagicBoxError:
            errors.update(dict.fromkeys(names, 'MAGIC_BOX_UNAVAILABLE'))
            continue
        for name, sent_at in names.items():
            if sent_at.date() < earliest:
                errors[name] = 'HISTORY_INCOMPLETE'
            if statuses[name] == 0:
                statuses[name] = 1
        for record in history:
            name = record['FileName'].lower()
            if name not in names or statuses[name] == 3:
                continue
            try:
                started = _local_time(record.get('StartTime'), now)
                if started > now + MACHINE_CLOCK_TOLERANCE:
                    raise ValueError('StartTime is in the future')
                if started < names[name]:
                    continue
                full_name = record.get('FullFileName')
                if isinstance(full_name, str) and full_name and PureWindowsPath(full_name).name.lower() != name:
                    errors[name] = 'AMBIGUOUS_MATCH'
                    continue
                if 'EndTime' not in record:
                    raise ValueError('Missing EndTime')
                ended = record['EndTime']
                if ended is None or isinstance(ended, str) and not ended.strip():
                    statuses[name] = 2
                elif started <= _local_time(ended, now) <= now + MACHINE_CLOCK_TOLERANCE:
                    statuses[name] = 3
                else:
                    raise ValueError('EndTime outside processing interval')
            except ValueError:
                errors[name] = 'HISTORY_INCOMPLETE'
