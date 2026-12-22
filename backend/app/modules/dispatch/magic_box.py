from __future__ import annotations

from app.core.sql_capacity import SqlCapacityError
from app.core.request_cancellation import SqlRequestCancelled

from dataclasses import dataclass, field
from datetime import date, datetime
import hashlib
import ipaddress
from pathlib import Path
from tempfile import TemporaryFile
import threading
import time
from typing import Any, Callable
from app.models.magic_box import MagicBoxSettings
from zoneinfo import ZoneInfo

import httpx

from app.modules.dispatch.magic_box_repository import CONFIG_KEYS, MagicBoxConfigRepository
from app.database.sqlserver import SqlServerConfigurationError, sqlserver_driver_errors
from app.core.report_deadline import (
    ReportOperationTimeout,
    ensure_time_remaining,
    remaining_seconds,
)


class MagicBoxError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        remote_status: int | str | None = None,
        outcome_unknown: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.remote_status = remote_status
        self.outcome_unknown = outcome_unknown


class MagicBoxConfigurationError(MagicBoxError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=503)


class MagicBoxTimeout(MagicBoxError):
    pass


class MagicBoxHistoryIncomplete(MagicBoxError):
    pass


@dataclass(frozen=True, slots=True)
class MagicBoxConfig:
    gateway: str
    token: str = field(repr=False)
    secret: str = field(repr=False)
    machine_ips: tuple[str, ...] = ()


def import_magic_box(repository: MagicBoxConfigRepository) -> MagicBoxSettings:
    """Only the explicit administrator import reads the legacy SQL Server."""
    try:
        rows = repository.configuration_rows()
    except (SqlCapacityError, SqlRequestCancelled, ReportOperationTimeout):
        raise
    except (SqlServerConfigurationError, OSError, RuntimeError, *sqlserver_driver_errors()):
        raise MagicBoxConfigurationError("无法读取旧魔盒配置，请检查数据源和只读权限") from None
    values: dict[str, str] = {}
    for row in rows:
        key = str(row.get("CONFIG_NAME") or row.get("config_name") or "").strip().upper()
        if key not in CONFIG_KEYS:
            continue
        if key in values:
            raise MagicBoxConfigurationError(f"旧魔盒配置键重复：{key}")
        values[key] = str(row.get("CONFIG_VALUE") or row.get("config_value") or "").strip()
    machines = dict.fromkeys(values[key] for key in CONFIG_KEYS[3:] if values.get(key))
    try:
        return MagicBoxSettings.model_validate({
            'gateway': values.get('CUTTER_GATEWAY'), 'token': values.get('CUTTER_TOKEN'),
            'secret': values.get('CUTTER_SECRET'), 'machine_ips': list(machines),
        })
    except ValueError:
        raise MagicBoxConfigurationError("旧魔盒地址、凭据或机床 IP 无效，请核对后导入") from None


class MagicBoxConfigProvider:
    """Use the immutable configuration pinned to the current operation."""

    def __init__(self, settings: MagicBoxSettings | None) -> None:
        self._config = MagicBoxConfig(
            settings.gateway, settings.token.get_secret_value(), settings.secret.get_secret_value(), settings.machine_ips
        ) if settings else None

    def get(self) -> MagicBoxConfig:
        if self._config is None:
            raise MagicBoxConfigurationError("请先在系统设置中配置魔盒派发")
        return self._config

    def public_status(self) -> dict[str, Any]:
        try:
            config = self.get()
            return {
                "configured": True,
                "gateway": config.gateway,
                "machine_ips": list(config.machine_ips),
                "message": "已加载魔盒派发配置。",
            }
        except MagicBoxError as exc:
            return {
                "configured": False,
                "gateway": None,
                "machine_ips": [],
                "message": str(exc),
            }


class MagicBoxClient:
    """Small FSCUT magic-box client with monotonic per-request signatures."""

    def __init__(
        self,
        config: MagicBoxConfig,
        *,
        timeout: float = 60,
        timezone: str = "Asia/Shanghai",
        transport=None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.timezone = timezone
        self.transport = transport
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self._time_offset_ms = 0
        self._last_timestamp = 0
        self._timestamp_lock = threading.Lock()

    def _timestamp(self) -> str:
        with self._timestamp_lock:
            candidate = int(self.clock_ms()) + self._time_offset_ms
            candidate = max(candidate, self._last_timestamp + 1)
            self._last_timestamp = candidate
            return str(candidate)

    def _headers(self) -> dict[str, str]:
        timestamp = self._timestamp()
        source = (
            f"timestamp={timestamp}&token={self.config.token}"
            f"&secret={self.config.secret}"
        )
        sign = hashlib.md5(source.encode("utf-8"), usedforsecurity=False).hexdigest()
        return {"token": self.config.token, "timestamp": timestamp, "sign": sign}

    def _client(self, timeout: float | None = None) -> httpx.Client:
        if not 1 <= float(self.timeout) <= 300:
            raise MagicBoxConfigurationError("魔盒请求超时配置必须在1至300秒之间")
        effective_timeout = self.timeout if timeout is None else max(
            0.001, min(float(self.timeout), float(timeout))
        )
        return httpx.Client(
            base_url=self.config.gateway,
            timeout=effective_timeout,
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        upload: bool = False,
        effect: bool = False,
        **kwargs,
    ) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if authenticated:
            headers.update(self._headers())
        try:
            ensure_time_remaining()
            remaining = remaining_seconds()
            timeout = self.timeout if remaining is None else remaining
            with self._client(timeout=timeout) as client:
                response = client.request(method, path, headers=headers, **kwargs)
            ensure_time_remaining()
        except ReportOperationTimeout:
            raise MagicBoxTimeout(
                "魔盒操作超过本次流程总时限，请稍后核对结果",
                status_code=504,
                outcome_unknown=upload or effect,
            ) from None
        except httpx.TimeoutException:
            raise MagicBoxTimeout(
                "魔盒请求超时；上传结果无法确认时不要盲目重复上传",
                outcome_unknown=upload or effect,
            ) from None
        except httpx.HTTPError:
            raise MagicBoxError("魔盒连接失败，请检查内网地址、端口和网络", outcome_unknown=upload or effect) from None
        try:
            payload = response.json()
            ensure_time_remaining()
        except ReportOperationTimeout:
            raise MagicBoxTimeout(
                "魔盒操作超过本次流程总时限，请稍后核对结果",
                status_code=504,
                outcome_unknown=upload or effect,
            ) from None
        except ValueError:
            raise MagicBoxError(
                f"魔盒返回HTTP {response.status_code}，但响应不是JSON",
                outcome_unknown=upload or effect,
            ) from None
        if not isinstance(payload, dict):
            raise MagicBoxError("魔盒响应格式不正确", outcome_unknown=upload or effect)
        remote_status = payload.get("status")
        if response.status_code != 200 or type(remote_status) is not int or remote_status != 0:
            message = str(payload.get("msg") or payload.get("error") or "请求失败").strip()
            if len(message) > 180:
                message = message[:180]
            raise MagicBoxError(
                f"魔盒返回失败：{message or '未知错误'}",
                remote_status=remote_status,
                # Only a valid business rejection proves that the operation did
                # not take effect. Transport/server/protocol failures do not.
                outcome_unknown=(upload or effect) and not (
                    response.status_code == 200
                    and type(remote_status) is int and remote_status != 0
                ),
            )
        return payload.get("data")

    def sync_time(self) -> dict[str, Any]:
        raw = self._request("GET", "/api/time", authenticated=False)
        try:
            box_time = datetime.strptime(str(raw), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            raise MagicBoxError("魔盒时间接口返回格式不正确") from None
        local_time = datetime.now(ZoneInfo(self.timezone)).replace(tzinfo=None)
        delta = int((box_time - local_time).total_seconds() * 1000)
        self._time_offset_ms = delta
        return {
            "box_time": box_time.isoformat(timespec="seconds"),
            "offset_seconds": round(delta / 1000, 3),
        }

    def list_machines(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/api/datacenter/list")
        if data is None:
            return []
        if not isinstance(data, list):
            raise MagicBoxError("魔盒机床列表格式不正确")
        output = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            ip = str(raw.get("serverIP") or "").strip()
            try:
                ipaddress.ip_address(ip)
            except ValueError:
                continue
            output.append(
                {
                    "machine_ip": ip,
                    "server_name": str(raw.get("serverName") or "").strip() or None,
                    "alive_time": raw.get("aliveTime"),
                    "applications": [
                        {
                            "name": str(item.get("appName") or "").strip(),
                            "version": str(item.get("appVer") or "").strip(),
                        }
                        for item in (raw.get("appInfos") or raw.get("apps") or [])
                        if isinstance(item, dict)
                    ],
                }
            )
        return output

    def machine_history(self, machine_ip: str, start_date: date, end_date: date) -> list[dict[str, Any]]:
        data = self._request("GET", "/api/monitor/machine/history", params={
            "ip": machine_ip, "startDate": start_date.isoformat(), "endDate": end_date.isoformat(),
        })
        if not isinstance(data, list) or any(not isinstance(row, dict) or not isinstance(row.get("FileName"), str) for row in data):
            raise MagicBoxHistoryIncomplete("魔盒加工历史响应缺少有效记录数组")
        return data

    def upload_task(
        self,
        *,
        task_identifier: str,
        task_name: str,
        file_path: Path,
        file_sha256: str,
        material: str | None,
        thickness: float | None,
        count: int,
    ) -> str:
        data = {
            "taskIdentifier": task_identifier,
            "taskName": task_name,
            "material": material or "",
            "thickness": str(thickness if thickness is not None else 0),
            "count": str(count),
        }
        request_started = False
        try:
            # The multipart encoder must read exactly the bytes we verified, even if the cache changes.
            with TemporaryFile() as stream:
                digest = hashlib.sha256()
                with file_path.open("rb") as source:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        stream.write(chunk)
                if digest.hexdigest() != file_sha256:
                    raise MagicBoxError("切割文件内容已变化，请重新核对", status_code=409)
                stream.seek(0)
                request_started = True
                remote_id = self._request(
                    "POST",
                    "/api/task/upload",
                    data=data,
                    files={
                        "taskFile": (
                            task_name,
                            stream,
                            "application/octet-stream",
                        )
                    },
                    upload=True,
                )
        except OSError:
            raise MagicBoxError("本地切割文件无法读取", status_code=409, outcome_unknown=request_started) from None
        if not isinstance(remote_id, str) or not remote_id.strip() or len(remote_id.strip()) > 128:
            raise MagicBoxError("魔盒上传成功但未返回有效任务UUID", outcome_unknown=True)
        remote_id = remote_id.strip()
        return remote_id

    def assign_task(self, *, task_identifier: str, machine_ip: str) -> None:
        self._request(
            "POST",
            "/api/task/assign",
            effect=True,
            json={"taskIdentifier": task_identifier, "machineIp": machine_ip},
        )

    def cancel_assignment(self, *, task_identifier: str) -> None:
        self._request(
            "POST",
            "/api/task/cancelAssign",
            effect=True,
            json={"taskIdentifier": task_identifier},
        )
