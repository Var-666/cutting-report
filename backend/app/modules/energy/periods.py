from __future__ import annotations

from bisect import bisect_left, bisect_right
import calendar
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from itertools import islice
from operator import itemgetter
import json
import logging
import threading
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter
from typing_extensions import NotRequired, TypedDict

from app.core.operations_logging import data_quality
from app.models.domain import DailyEquipmentMetrics, EquipmentRecord, to_primitive
from app.modules.energy.client import EnergyApiClient, EnergyApiError, EnergyReadingSource
from app.modules.reports.cache_policy import report_ttl
from app.modules.reports.periods import validate_monthly_range
from app.modules.reports.closing_comparison import complete_sum
from app.modules.energy.tasks import (
    STATUS_TEXT, observe_task_energy, overlapping_energy_tasks, task_energy_note, task_intervals, task_meter_consumption,
)
from app.modules.energy.meter import interval_consumption, local_time, make_series, sampling_policy
from app.modules.energy.equipment import energy_coverage_percent, mock_energy, sort_equipment_records, summarize_equipment


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.energy_period_service')
LABELS = {**STATUS_TEXT, "partial": "已有数据", "pending": "时段未结束",
          "future": "日期未到", "not_queried": "尚未查询", "missing": "缺少有效边界读数"}
CHANNELS = ("gas", "electricity")


def channel_result(value=None, status="missing", **extra):
    return {"value": value, "status": status, "label": LABELS.get(status, status), **extra}


def total_channel(rows, channel):
    values = [row[channel] for row in rows if row[channel]["value"] is not None]
    complete_count = sum(value["status"] in {"measured", "interpolated"} for value in values)
    estimated_count = sum(value["status"] == "interpolated" or value.get("estimated_count", 0) > 0 for value in values)
    total = sum((Decimal(str(value["value"])) for value in values), Decimal("0")) if values else None
    status = ("missing" if not values else "partial" if complete_count < len(rows)
              else "interpolated" if estimated_count else "measured")
    return channel_result(total, status, valid_count=len(values), complete_count=complete_count,
                          expected_count=len(rows), estimated_count=estimated_count)


class TaskEnergyData(TypedDict):
    energy_coverage_percent: int
    report_date: str
    period_start: str
    period_end: str
    records: list[EquipmentRecord]
    summary: dict
    units: dict[str, str]
    equipment_scope: list[str]
    source_task_count: int
    excluded_task_count: int
    energy_notice: str
    warning: str
    configuration_error: str | None
    energy_connected: bool
    source_failed: NotRequired[bool]
    data_updated_at: NotRequired[datetime | None]


task_energy_snapshot = TypeAdapter(TaskEnergyData)


class EquipmentMetricsSource(Protocol):
    def fetch_equipment_month_metrics(
        self, report_month: date, *, force: bool = False,
    ) -> dict[str, DailyEquipmentMetrics]: ...

    def fetch_equipment_range_metrics(
        self, start_date: date, end_exclusive: date, *, force: bool = False,
    ) -> dict[str, DailyEquipmentMetrics]: ...


def _metered_summary(rows: list[EquipmentRecord]) -> dict:
    summary = summarize_equipment(rows)
    if summary["has_energy_data"]:
        incomplete = summary["gas_missing_count"] or summary["electricity_missing_count"]
        summary["energy_data_mode"] = "partial" if incomplete else "metered"
    return summary


class EnergyPeriodService:
    """Read-only meter queries + local daily snapshots for one configured machine.

    An hour means [HH:00, next HH:00]. A day means local midnight to next
    midnight. Never substitute the first/last available sample for that boundary.
    Monthly records are built from saved daily reports; synchronization is explicit.
    """

    def __init__(self, settings, repository, *, client: EnergyReadingSource | None = None,
                 clock=None, query_service: EquipmentMetricsSource | None = None):
        self.settings = settings
        self.repository = repository
        self.client = client or EnergyApiClient(settings)
        self.clock = clock or (lambda: datetime.now(ZoneInfo(settings.timezone)))
        self.query_service = query_service
        self._lock = threading.RLock()
        self._month_sync_locks = [threading.Lock() for _ in range(12)]
        self.on_snapshot_saved: Callable[[date, date], None] | None = None

    def now(self):
        stamp = self.clock()
        return stamp.astimezone(ZoneInfo(self.settings.timezone)).replace(tzinfo=None) if stamp.tzinfo else stamp

    @property
    def electricity_ids(self):
        return tuple(key.lower() for key in self.settings.energy_report_electricity_parameter_ids)

    @property
    def equipment_ids(self):
        return tuple(
            value.strip() for value in self.settings.energy_report_equipment_ids
            if value and value.strip()
        )

    @property
    def normalized_equipment_ids(self):
        return frozenset(value.casefold() for value in self.equipment_ids)

    def _partition_tasks(
        self, records: list[EquipmentRecord],
    ) -> tuple[list[EquipmentRecord], list[EquipmentRecord]]:
        allowed = self.normalized_equipment_ids
        mapped, unmapped = [], []
        for row in records:
            if (row.equipment_id or "").strip().casefold() in allowed:
                mapped.append(row)
            else:
                unmapped.append(row)
        return mapped, unmapped

    def filter_task_records(self, records: list[EquipmentRecord]) -> list[EquipmentRecord]:
        mapped, _ = self._partition_tasks(records)
        return mapped

    @property
    def gas_id(self):
        return self.settings.energy_gas_parameter_id.lower()

    @property
    def source_key(self):
        cfg = self.settings
        # Credentials are never persisted. Account identity prevents cross-account reuse.
        scope = ["hourly-v2", cfg.energy_api_base_url.rstrip("/"), cfg.energy_api_username,
                 self.gas_id, sorted(self.electricity_ids), cfg.timezone,
                 cfg.energy_gas_unit, cfg.energy_electricity_unit,
                 cfg.energy_gas_factor, cfg.energy_electricity_factor,
                 cfg.energy_report_max_gap_seconds, cfg.energy_allow_interpolation,
                 sorted(self.normalized_equipment_ids)]
        return sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()

    @property
    def history_source_key(self):
        try:
            policy = sampling_policy(self.settings)
        except ValueError:
            policy = "invalid"
        return sha256(json.dumps([self.source_key, policy], default=str, sort_keys=True).encode()).hexdigest()

    def day_source_key(self, report_date):
        # Preserve the exact historical namespace. Only affected days require a
        # fresh snapshot, so old permissive results cannot pass as revalidated.
        try:
            policy = sampling_policy(self.settings)
        except ValueError:
            return self.source_key  # configuration_error handles invalid settings
        end = datetime.combine(report_date + timedelta(days=1), time.min)
        if not policy or end <= policy["sampling_change_at"]:
            return self.source_key
        scope = [self.source_key, "sampling-transition-v1",
                 policy["sampling_change_at"].isoformat(), policy["new_max_gap_seconds"]]
        return sha256(json.dumps(scope).encode()).hexdigest()

    def configuration_error(self):
        cfg = self.settings
        if not cfg.energy_connected:
            return "暂未接入"
        if not cfg.energy_api_enabled:
            return "尚未启用能管接口，请配置 ENERGY_API_ENABLED 和内网账号。"
        if not cfg.energy_api_username or not cfg.energy_api_password:
            return "尚未配置能管账号或密码。"
        try:
            sampling_policy(cfg)
            for factor in (cfg.energy_gas_factor, cfg.energy_electricity_factor):
                number = Decimal(factor)
                if not number.is_finite() or number <= 0:
                    raise ValueError()
            if not 60 <= cfg.energy_report_max_gap_seconds <= 3600:
                raise ValueError()
        except (ValueError, InvalidOperation):
            return "换算因子、采样切换时间或间隔配置无效。"
        return None

    def metadata(self):
        cfg = self.settings
        unit = cfg.energy_electricity_unit or "kWh"
        return {"units": {"gas": cfg.energy_gas_unit or "原始单位待确认", "electricity": unit},
                "notice": "", "source_name": "电表合计 / 气量计", "timezone": cfg.timezone,
                "configuration_error": self.configuration_error(),
                "energy_connected": cfg.energy_connected,
                "equipment_scope": list(self.equipment_ids),
                "parameters": {"electricity": list(self.electricity_ids), "gas": self.gas_id}}

    def blank_day(self, report_date, *, status="not_queried"):
        now = self.now()
        start = datetime.combine(report_date, time.min)
        rows = []
        for hour in range(24):
            left, right = start + timedelta(hours=hour), start + timedelta(hours=hour + 1)
            state = "future" if report_date > now.date() else "pending" if right > now else status
            rows.append({"hour": hour, "label": f"{hour:02d}:00—{hour + 1:02d}:00",
                         "start": left.isoformat(), "end": right.isoformat(),
                         **{key: channel_result(status=state) for key in CHANNELS}})
        return {"report_date": report_date.isoformat(), "rows": rows,
                "summary": {key: total_channel(rows, key) for key in CHANNELS},
                "updated_at": None, "saved": False, "sync_ok": False,
                "is_today": report_date == now.date(), "warning": ""}

    def _failed(self, report_date, cached, message):
        report = cached or self.blank_day(report_date, status="unavailable")
        return {**report, **self.metadata(), "sync_ok": False,
                "is_today": report_date == self.now().date(),
                "warning": message + (" 显示上次已保存结果，未覆盖历史记录。" if cached else "")}

    def _snapshot_due(self, report_date, cached, now):
        if not self._has_valid_hours(cached):
            return True
        # A snapshot made before midnight is provisional even if still within TTL.
        if report_date < now.date() and cached.get("is_today"):
            return True
        try:
            age = (now - datetime.fromisoformat(cached["updated_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return True
        ttl = report_ttl(self.settings, report_date, today=now.date())
        return not 0 <= age < ttl

    def _observe_day(self, report_date, source_key, report, *, failure=None, padding=timedelta()):
        if failure:
            state, message = failure
            level = (logging.WARNING if report and not self._snapshot_due(report_date, report, self.now())
                     else logging.ERROR)
            missing = estimated = None
            data_as_of = report.get('updated_at') if report else None
        else:
            cutoff = (self.now() - padding).isoformat()
            closed = [row for row in report['rows'] if row['end'] <= cutoff]
            channels = [row[channel] for row in closed for channel in CHANNELS]
            if not channels:
                return
            missing = sum(value['value'] is None for value in channels)
            estimated = sum(value['status'] in ('estimated', 'interpolated') for value in channels)
            data_as_of = max((row['end'] for row in closed if any(row[channel]['value'] is not None for channel in CHANNELS)),
                             default=None)
            if any(value['status'] == 'counter_reset' for value in channels):
                state, message, level = 'counter_reset', '能耗累计读数回退，部分时段无法确认', logging.ERROR
            elif missing:
                state, message = 'missing_readings', '应有采样的能耗时段缺少有效读数'
                level = logging.ERROR if missing == len(channels) else logging.WARNING
            else:
                state, message, level = 'verified', '受影响日已重新确认全部到期能耗时段', logging.INFO
        day = report_date.isoformat()
        data_quality(logger, 'ENERGY_DAY_DATA_QUALITY', message, scope=(day,), level=level, state=state,
                     line_id=self.settings.device_id, source_id=f'energy:{source_key}', stage='energy_day',
                     period_start=day, period_end=day, data_as_of=data_as_of, missing_count=missing, estimated_count=estimated)

    @staticmethod
    def _has_valid_hours(report: dict | None) -> bool:
        return report is not None and any(report["summary"][key]["valid_count"] > 0 for key in CHANNELS)

    def _can_save_day(self, report: dict, previous: dict | None) -> bool:
        if not self._has_valid_hours(report):
            return False
        return previous is None or all(
            report["summary"][key]["valid_count"] >= previous["summary"][key]["valid_count"] for key in CHANNELS
        )

    def get_day(self, report_date: date, *, force=False):
        with self._lock:
            source_key = self.day_source_key(report_date)
            previous = self.repository.get_day(source_key, report_date.isoformat())
            # Keep the original row for the conditional write, even if an older release saved an empty day.
            cached = previous if self._has_valid_hours(previous) else None
            outdated = (source_key != self.source_key and not cached
                        and self.repository.get_day(self.source_key, report_date.isoformat()))
            now = self.now()
            if report_date > now.date():
                return to_primitive({**self.blank_day(report_date), **self.metadata(), "warning": "未来日期不查询。"})
            error = self.configuration_error()
            if error:
                if self.settings.energy_connected and self.settings.energy_api_enabled:
                    self._observe_day(report_date, source_key, cached,
                                      failure=('configuration_invalid', '已启用的能耗查询配置未通过校验'))
                return to_primitive(self._failed(report_date, cached, error))
            if cached and not force and not self._snapshot_due(report_date, cached, now):
                return {**cached, **self.metadata(), "is_today": report_date == now.date(), "from_cache": True}

            start = datetime.combine(report_date, time.min)
            end = start + timedelta(days=1)
            padding = timedelta(seconds=max(self.settings.energy_report_max_gap_seconds,
                                            sampling_policy(self.settings).get("new_max_gap_seconds", 0)))
            try:
                readings, fresh = self.client.fetch_observed(
                    (self.gas_id, *self.electricity_ids), start - padding, min(end + padding, now), force=force,
                )
                report = self.calculate_day(report_date, make_series(readings, (self.gas_id, *self.electricity_ids), self.settings.timezone))
            except EnergyApiError as exc:
                message = '能耗平台取数失败，已保留原快照' if cached else '能耗平台取数失败，当前日数据不可用'
                self._observe_day(report_date, source_key, cached, failure=('source_failed', message))
                message = str(exc)
                if outdated:
                    message += " 该日旧快照已保留，但尚未通过新采样规则校验，请重新同步。"
                return {**to_primitive(self._failed(report_date, cached, message)), "source_failed": True}
            if not self._can_save_day(report, cached):
                if fresh:
                    self._observe_day(report_date, source_key, report, padding=padding)
                if cached:
                    return {**self._failed(report_date, cached, "仪表有效时段减少。"), "source_failed": True}
                return to_primitive({**report, **self.metadata(), "from_cache": False})
            report.update(updated_at=now.isoformat(timespec="seconds"), saved=True, sync_ok=True)
            report = to_primitive(report)
            if not self.repository.save_day(source_key, report, previous=previous):
                latest = self.repository.get_day(source_key, report_date.isoformat())
                return {**latest, **self.metadata(), "from_cache": True}
            if self.on_snapshot_saved is not None:
                self.on_snapshot_saved(report_date, report_date)
            if fresh:
                self._observe_day(report_date, source_key, report, padding=padding)
            return {**report, **self.metadata(), "from_cache": False}

    def calculate_day(self, report_date: date, series: dict) -> dict:
        report = self.blank_day(report_date, status="missing")
        for row in report["rows"]:
            if row["gas"]["status"] in {"pending", "future"}:
                continue
            start, end = datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"])

            def calculate(key, factor):
                result = interval_consumption(series[key], start, end,
                    max_gap_seconds=self.settings.energy_report_max_gap_seconds,
                    interpolate=self.settings.energy_allow_interpolation, factor=Decimal(factor),
                    **sampling_policy(self.settings))
                return {"parameter_id": key, **result}

            gas = calculate(self.gas_id, self.settings.energy_gas_factor)
            row["gas"] = channel_result(gas["value"], gas["status"], evidence=gas)
            meters = [calculate(key, self.settings.energy_electricity_factor) for key in self.electricity_ids]
            failure = next((meter["status"] for meter in meters if meter["value"] is None), None)
            status = failure or ("interpolated" if any(meter["status"] == "interpolated" for meter in meters) else "measured")
            value = None if failure else sum((meter["value"] for meter in meters), Decimal("0"))
            row["electricity"] = channel_result(value, status, evidence=meters)
        report["summary"] = {key: total_channel(report["rows"], key) for key in CHANNELS}
        report["sample_counts"] = {key: len(points) for key, (points, _) in series.items()}
        return report

    def closing_meter_coverage(self, windows):
        """Read valid saved hours and their coverage for each comparison window."""
        hours = {}
        if self.settings.energy_connected and windows:
            first = min(start.date() for start, _ in windows)
            last = max(end.date() for _, end in windows)
            sources = {
                day.isoformat(): self.day_source_key(day)
                for day in (first + timedelta(days=offset) for offset in range((last - first).days + 1))
            }
            months = {(source, stamp[:7]) for stamp, source in sources.items()}
            for source, month in sorted(months):
                for snapshot in self.repository.list_month(source, month):
                    if sources.get(snapshot["report_date"]) == source:
                        hours.update({row["start"]: row for row in snapshot["rows"]})
        result = {}
        for window in windows:
            start, end = (value.replace(tzinfo=None) for value in window)
            count = (end - start) // timedelta(hours=1)
            rows = [hours.get((start + timedelta(hours=offset)).isoformat()) for offset in range(count)]
            channels = {}
            for channel in CHANNELS:
                values = [Decimal(str(row[channel]["value"])) for row in rows
                          if row and row[channel]["status"] in {"measured", "interpolated"}
                          and row[channel]["value"] is not None]
                channels[channel] = {
                    "value": sum(values) if values else None,
                    "valid_count": len(values),
                    "expected_count": count,
                }
            result[window] = channels
        return result

    def equipment_day(self, day: date, records: list[EquipmentRecord], *, force: bool = False) -> dict:
        """The equipment endpoint lists all tasks, including those outside the meter scope."""
        if self.settings.effective_data_source_mode == "demo" and self.settings.energy_connected:
            rows = sort_equipment_records(mock_energy(records))
            summary = summarize_equipment(rows, "mock")
            notice = "气耗和电耗为系统生成的稳定模拟数据，仅用于演示，不可用于结算或考核。"
            units = {"gas": "Nm³（模拟）", "electricity": "kWh（模拟）"}
        else:
            mapped, unmapped = self._partition_tasks(records)
            metadata = self._task_metadata()
            try:
                rows, notice = self._meter_tasks(day, day, mapped, metadata, force=force)
            except EnergyApiError as exc:
                raise ConnectionError("能耗取数失败，保留原统计结果") from exc
            rows.extend(replace(row, gas_consumption=None, electricity_consumption=None,
                                gas_data_status="unmapped", electricity_data_status="unmapped",
                                energy_note=STATUS_TEXT["unmapped"], energy_details={}) for row in unmapped)
            rows = sort_equipment_records(rows)
            summary = _metered_summary(rows)
            units = metadata["units"]
        limit = self.settings.report_max_detail_rows
        return to_primitive({"report_date": day.isoformat(), "records": rows[:limit],
                             "summary": summary, "energy_notice": notice,
                             "units": units, "truncated": len(rows) > limit})

    def get_task_day(self, report_date: date, records: list[EquipmentRecord], *, force: bool = False) -> TaskEnergyData:
        return self.get_task_range(report_date, report_date, records, force=force)

    def get_task_range(self, start_date: date, end_date: date, records: list[EquipmentRecord], *,
                       force: bool = False) -> TaskEnergyData:
        mapped = self.filter_task_records(records)
        metadata = self._task_metadata()
        try:
            rows, warning = self._meter_tasks(start_date, end_date, mapped, metadata, force=force)
            source_failed = False
        except EnergyApiError as exc:
            warning = str(exc)
            source_failed = True
            rows = [replace(row, gas_consumption=None, electricity_consumption=None,
                            gas_data_status="unavailable", electricity_data_status="unavailable",
                            energy_note=warning, energy_details={}) for row in mapped]
        ordered = sort_equipment_records(rows)
        summary = _metered_summary(ordered)
        report: TaskEnergyData = {
            "report_date": start_date.isoformat(),
            "period_start": start_date.isoformat(),
            "period_end": end_date.isoformat(),
            "records": ordered,
            "summary": summary,
            "energy_coverage_percent": energy_coverage_percent(summary),
            "units": metadata["units"],
            "equipment_scope": metadata["equipment_scope"],
            "source_task_count": len(records),
            "excluded_task_count": len(records) - len(mapped),
            "energy_notice": "",
            "warning": warning,
            "configuration_error": metadata["configuration_error"],
            "energy_connected": metadata["energy_connected"],
        }
        if source_failed:
            report["source_failed"] = True
        if report["energy_connected"] and (
            summary["electricity_missing_count"] or summary["gas_missing_count"] or report["excluded_task_count"]
        ):
            incomplete = (row for row in report["records"]
                          if row.electricity_consumption is None or row.gas_consumption is None)
            samples = [
                {
                    "start": to_primitive(row.production_time), "end": to_primitive(row.production_end_time),
                    "electricity": row.electricity_data_status, "gas": row.gas_data_status,
                    "electricity_meters": [(meter["status"], meter.get("sample_count")) for meter in
                                           row.energy_details.get("electricity", {}).get("meters", [])],
                }
                for row in islice(incomplete, 5)
            ]
            logger.info(
                "task_energy_incomplete line=%s start=%s end=%s electricity_missing=%d gas_missing=%d "
                "excluded=%d warning=%r samples=%r",
                self.settings.device_id, start_date, end_date, summary["electricity_missing_count"],
                summary["gas_missing_count"], report["excluded_task_count"], report["warning"], samples,
            )
        return report

    def _task_metadata(self) -> dict:
        metadata = self.metadata()
        if not metadata["configuration_error"] and not 1 <= self.settings.energy_max_gap_seconds <= 3600:
            metadata["configuration_error"] = "任务采样间隔配置无效"
        return metadata

    def _meter_tasks(self, report_date: date, end_date: date, mapped: list[EquipmentRecord],
                     metadata: dict, *, force: bool) -> tuple[list[EquipmentRecord], str]:
        units = metadata["units"]
        clean = [replace(row, gas_consumption=None, electricity_consumption=None,
                         gas_data_status="missing", electricity_data_status="missing",
                         energy_note=None, energy_details={}) for row in mapped]
        error = metadata["configuration_error"]
        if error:
            status = "unavailable" if self.settings.energy_connected else "not_connected"
            unavailable = [replace(row, gas_data_status=status,
                                   electricity_data_status=status, energy_note=error)
                           for row in clean]
            return unavailable, error

        if not clean:
            return [], ""

        intervals = task_intervals(clean, self.settings.timezone)
        conflicts = overlapping_energy_tasks(intervals)
        usable = {task_id: interval for task_id, interval in intervals.items() if task_id not in conflicts}

        ids = (self.gas_id, *self.electricity_ids)
        series = {}
        policy = sampling_policy(self.settings)
        if usable:
            first = min(item[0] for item in usable.values())
            last = max(item[1] for item in usable.values())
            source_key = self.history_source_key
            padding = timedelta(seconds=max(self.settings.energy_max_gap_seconds,
                                            policy.get("new_max_gap_seconds", 0)))
            cutoff = self.now() - padding
            try:
                readings, fresh = self.client.fetch_observed(ids, first - padding, last + padding, force=force)
                series = make_series(readings, ids, self.settings.timezone)
            except EnergyApiError:
                observe_task_energy(self.settings, source_key, usable, cutoff, report_date, end_date)
                raise

        output = []
        for row in clean:
            status = ("invalid_interval" if row.task_id not in intervals
                      else "overlap" if row.task_id in conflicts else None)
            if status:
                output.append(replace(row, gas_data_status=status,
                                      electricity_data_status=status,
                                      energy_note=STATUS_TEXT[status]))
                continue

            start, end = usable[row.task_id]

            gas, meters, electric_value, electric_status = task_meter_consumption(
                series, start, end, gas_id=self.gas_id, electricity_ids=self.electricity_ids,
                gas_factor=Decimal(self.settings.energy_gas_factor),
                electricity_factor=Decimal(self.settings.energy_electricity_factor),
                max_gap_seconds=self.settings.energy_max_gap_seconds,
                interpolate=self.settings.energy_allow_interpolation, policy=policy)
            details = {
                "method": "cumulative_difference",
                "scope": "任务实际开始至结束（含期间待机）",
                "start": start,
                "end": end,
                "gas": {**gas, "unit": units["gas"]},
                "electricity": {"meters": meters, "unit": units["electricity"]},
            }
            output.append(replace(
                row,
                gas_consumption=gas["value"],
                electricity_consumption=electric_value,
                gas_data_status=gas["status"],
                electricity_data_status=electric_status,
                energy_note=task_energy_note(gas, meters, electric_status),
                energy_details=details,
            ))

        if usable and fresh:
            observe_task_energy(self.settings, source_key, usable, cutoff, report_date, end_date, records=output)
        warning = "存在时间重叠任务，相关行未计入汇总。" if conflicts else ""
        return output, warning

    def get_month(self, report_month, *, month_metrics=None, force=False):
        year, month = map(int, report_month.split("-"))
        count = calendar.monthrange(year, month)[1]
        if month_metrics is None:
            month_metrics = (self.query_service.fetch_equipment_month_metrics(date(year, month, 1), force=force)
                             if self.query_service is not None else {})
        legacy = {item["report_date"]: item for item in self.repository.list_month(self.source_key, report_month)}
        saved = {}
        keys = {self.day_source_key(date(year, month, number)) for number in range(1, count + 1)}
        for source_key in keys:
            candidates = legacy.values() if source_key == self.source_key else self.repository.list_month(source_key, report_month)
            for item in candidates:
                if self.day_source_key(date.fromisoformat(item["report_date"])) == source_key:
                    saved[item["report_date"]] = item
        resync_dates = sorted(set(legacy) - set(saved))
        today = self.now().date()
        rows = []
        for number in range(1, count + 1):
            stamp = date(year, month, number)
            stored = saved.get(stamp.isoformat())
            if not self._has_valid_hours(stored):
                stored = None
            metrics = month_metrics.get(stamp.isoformat(), {})
            seconds = metrics.get("work_time_seconds", 0)
            state = "future" if stamp > today else "not_queried"
            row = {"report_date": stamp.isoformat(), "saved": bool(stored),
                   "updated_at": stored["updated_at"] if stored else None,
                   "is_future": stamp > today, "is_today": stamp == today,
                   "needs_resync": stamp.isoformat() in resync_dates,
                   "task_count": (None if stamp > today else int(metrics.get("task_count", 0))),
                   "work_time_seconds": (None if stamp > today or seconds is None else int(seconds))}
            for key in CHANNELS:
                row[key] = stored["summary"][key] if stored else channel_result(status=state,
                    valid_count=0, complete_count=0, expected_count=24, estimated_count=0)
            rows.append(row)
        elapsed = [row for row in rows if not row["is_future"]]
        return to_primitive({"report_month": report_month, "rows": rows,
            "summary": {key: total_channel(elapsed, key) for key in CHANNELS},
            "total_task_count": sum(row["task_count"] or 0 for row in elapsed),
            "total_work_time_seconds": complete_sum((row["work_time_seconds"] for row in elapsed), 0),
            "saved_day_count": sum(row["saved"] for row in rows),
            "elapsed_day_count": len(elapsed), "calendar_day_count": count,
            "resync_dates": resync_dates,
            **self.metadata(), "storage_notice": ""})

    def get_monthly_range(self, start_date: date, end_date: date, *, force=False):
        validate_monthly_range(start_date, end_date)
        metrics = (self.query_service.fetch_equipment_range_metrics(
            start_date, end_date + timedelta(days=1), force=force,
        ) if self.query_service is not None else {})

        selected_daily_rows = []
        monthly_rows = []
        current = start_date.replace(day=1)
        while current <= end_date:
            report_month = current.strftime("%Y-%m")
            month_metrics = {
                key: value for key, value in metrics.items()
                if key.startswith(report_month + "-")
            }
            report = self.get_month(report_month, month_metrics=month_metrics)
            rows = [
                row for row in report["rows"]
                if start_date.isoformat() <= row["report_date"] <= end_date.isoformat()
            ]
            selected_daily_rows.extend(rows)
            monthly_rows.append({
                "report_date": report_month,
                "task_count": sum(row["task_count"] or 0 for row in rows),
                "work_time_seconds": complete_sum((row["work_time_seconds"] for row in rows if not row["is_future"]), 0),
                "electricity": total_channel(rows, "electricity"),
                "gas": total_channel(rows, "gas"),
            })
            current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)

        return to_primitive({
            "period_start": start_date.isoformat(),
            "period_end": end_date.isoformat(),
            "rows": monthly_rows,
            "summary": {
                key: total_channel(selected_daily_rows, key) for key in CHANNELS
            },
            "total_task_count": sum(row["task_count"] or 0 for row in selected_daily_rows),
            "total_work_time_seconds": complete_sum((row["work_time_seconds"] for row in selected_daily_rows if not row["is_future"]), 0),
            "saved_day_count": sum(bool(row["saved"]) for row in selected_daily_rows),
            "elapsed_day_count": sum(not row["is_future"] for row in selected_daily_rows),
            "calendar_day_count": len(selected_daily_rows),
            "missing_day_count": sum(
                not row["saved"] and not row["is_future"]
                for row in selected_daily_rows
            ),
            **self.metadata(),
        })

    def sync_month(self, report_month: date, *, force: bool = False) -> int:
        """Backfill one month's daily snapshots without blocking report reads."""
        month_start = report_month.replace(day=1)
        next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        today = self.now().date()
        last_day = min(next_month - timedelta(days=1), today)
        if last_day < month_start:
            return 0
        error = self.configuration_error()
        if error:
            raise EnergyApiError(error)

        sync_lock = self._month_sync_locks[
            (month_start.year * 12 + month_start.month) % len(self._month_sync_locks)
        ]
        with sync_lock:
            missing = []
            now = self.now()
            stamp = month_start
            while stamp <= last_day:
                source_key = self.day_source_key(stamp)
                cached = self.repository.get_day(source_key, stamp.isoformat())
                if force or self._snapshot_due(stamp, cached, now):
                    missing.append((stamp, cached))
                stamp += timedelta(days=1)
            if not missing:
                return 0

            start = datetime.combine(month_start, time.min)
            end = datetime.combine(last_day + timedelta(days=1), time.min)
            now = self.now()
            padding = timedelta(
                seconds=max(
                    self.settings.energy_report_max_gap_seconds,
                    sampling_policy(self.settings).get("new_max_gap_seconds", 0),
                )
            )
            readings, fresh = self.client.fetch_observed(
                (self.gas_id, *self.electricity_ids),
                start - padding,
                min(end + padding, now),
                force=force, monthly=True,
            )
            updated_at = now.isoformat(timespec="seconds")
            saved_count = 0
            series = make_series(readings, (self.gas_id, *self.electricity_ids), self.settings.timezone)
            for stamp, cached in missing:
                source_key = self.day_source_key(stamp)
                day_start = datetime.combine(stamp, time.min)
                day_end = day_start + timedelta(days=1)
                daily = {}
                for key, (points, invalid) in series.items():
                    left = bisect_left(points, day_start - padding, key=itemgetter(0))
                    right = bisect_right(points, day_end + padding, key=itemgetter(0))
                    daily[key] = (points[left:right], invalid)
                report = (self.calculate_day(stamp, daily) if any(points for points, _ in daily.values())
                          else self.blank_day(stamp))
                if not self._can_save_day(report, cached):
                    if fresh:
                        self._observe_day(stamp, source_key, report, padding=padding)
                    continue
                report.update(
                    updated_at=updated_at,
                    saved=True,
                    sync_ok=True,
                    is_today=stamp == today,
                )
                if self.repository.save_day(source_key, to_primitive(report), previous=cached):
                    saved_count += 1
                    if fresh:
                        self._observe_day(stamp, source_key, report, padding=padding)
            if saved_count and self.on_snapshot_saved is not None:
                self.on_snapshot_saved(month_start, last_day)
            return saved_count
