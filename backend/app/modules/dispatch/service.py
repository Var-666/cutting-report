from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID
import re
import logging
from typing import Any, Callable, Literal, Never
from zoneinfo import ZoneInfo


from app.core.operations_logging import event
from app.config import Settings
from app.modules.dispatch.repository import (
    NO_CATALOG_REVISION, DispatchChange, DispatchDownload, DispatchGuard, DispatchRepository, DispatchUpload, dispatch_retry_safe,
)
from app.modules.dispatch.contracts import PdmProcessingStatusItem
from app.modules.dispatch.processing_status import query_processing_status
from app.database.sqlserver import LegacySqlServerQueryError, SqlServerConfigurationError, sqlserver_driver_errors
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.modules.pdm.repository import SqlServerPdmRepository
from app.core.file_names import file_suffix, fit_file_name
from app.services.file_download_service import DownloadError, DownloadSourceMismatch, FileDownloadService, build_catalog_path, download_filename, safe_component
from app.services.file_source import FileSource, normalize_relative_path
from app.modules.dispatch.magic_box import (
    MagicBoxClient,
    MagicBoxConfig,
    MagicBoxConfigProvider,
    MagicBoxError,
)
from app.core.report_deadline import operation_deadline


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.cutting_dispatch_service')


PDM_QUERY_FAILURE = "切割文件库查询失败，请检查 PDM 数据库连接后重试"


def pdm_query_errors() -> tuple[type[Exception], ...]:
    return (SqlServerConfigurationError, LegacySqlServerQueryError, *sqlserver_driver_errors())


class CuttingDispatchError(RuntimeError):
    pass


class CuttingFileNotFoundError(CuttingDispatchError):
    pass


class DispatchNotFoundError(CuttingDispatchError):
    pass


class DispatchConflictError(CuttingDispatchError):
    pass


class DuplicateDispatchError(CuttingDispatchError):
    def __init__(self, dispatch: dict[str, Any]) -> None:
        self.dispatch = dispatch
        super().__init__(f"同一文件版本已存在进行中的派发任务：{dispatch['dispatch_id']}")


STATUS_LABELS = {
    "waiting_source": "等待文件服务",
    "ready": "待派发",
    "downloading": "正在准备文件",
    "downloaded": "文件已就绪",
    "pushing": "正在推送",
    "sent": "已派发",
    "download_failed": "文件准备失败",
    "push_failed": "推送失败",
    "cancelled": "已取消指派",
}

STAGE_LABELS = {
    "created": "已创建",
    "downloading": "准备文件",
    "file_ready": "文件校验完成",
    "uploading": "上传魔盒",
    "uploaded": "魔盒已接收",
    "assigning": "指派机床",
    "complete": "推送完成",
    "download_failed": "文件准备失败",
    "download_interrupted": "文件准备被中断",
    "upload_failed": "上传失败",
    "upload_unknown": "上传结果待核对",
    "assign_failed": "机床指派失败",
    "assign_interrupted": "机床指派被中断",
    "assign_unknown": "机床指派结果待核对",
    "cancelling": "取消机床指派",
    "cancel_unknown": "取消结果待核对",
    "cancelled": "已取消指派",
}

STANDARD_INSTRUCTION_NAME = re.compile(
    r"^[PSWLZ](?P<segment>[A-Z0-9]*?[A-Z])(?P<thickness>\d{3}).{2}",
    re.IGNORECASE,
)


def valid_segment(segment: str) -> bool:
    return 0 < len(segment) <= 80 and not any(ord(char) < 32 or ord(char) == 127 for char in segment)


def standard_instruction_segment(filename: str) -> str | None:
    basename = str(filename).strip().replace("\\", "/").split("/")[-1]
    stem, separator, extension = basename.rpartition(".")
    if separator and extension.lower() not in {"gen", "txt"}:
        return None
    match = STANDARD_INSTRUCTION_NAME.match(stem if separator else basename)
    if match is None or int(match.group("thickness")) == 0:
        return None
    segment = match.group("segment").upper()
    return segment if valid_segment(segment) else None


def magic_box_upload_name(ship_no: str | None, segment: str | None, version: str, filename: str) -> str:
    label = f"V{version[1:]}" if version[:1].lower() == "v" else f"V{version}"
    prefix = "_".join(safe_component(part) for part in (ship_no, segment, label) if part)
    try:
        return fit_file_name(f"{prefix}_{filename}", 255)
    except ValueError as exc:
        raise CuttingDispatchError(str(exc)) from None


def _upload_name(item: dict[str, Any], ship_no: str | None, segment: str | None) -> str:
    version = str(item.get("version") or "").strip() or str(item.get("version_id") or "").strip() or "0"
    try:
        filename = download_filename(item["document_no"], version, item["relative_path"])
    except DownloadError as exc:
        raise CuttingDispatchError(str(exc)) from None
    return magic_box_upload_name(ship_no, segment, version, filename)


def _execution_blocker(item: dict[str, Any], source: FileSource) -> str | None:
    status = item["status"]
    if item["is_simulation"] or source.mode == "mock":
        return "模拟PDM或模拟文件不允许推送到真实魔盒"
    if status == "waiting_source":
        return None if source.status()["enabled"] else "文件下载服务尚未可用"
    if status in {"ready", "downloaded", "download_failed"} or dispatch_retry_safe(item):
        return None
    if status == "push_failed":
        if item["stage"] == "upload_unknown":
            return "上次上传结果未知，请先在魔盒中按任务标识核对，禁止盲目重复上传"
        return "远端执行结果尚未确认，请先人工核对，禁止盲目重复执行"
    return f"当前状态“{STATUS_LABELS[status]}”不允许再次推送"


def _cancellation_blocker(item: dict[str, Any]) -> str | None:
    if not item.get("remote_task_id") or item["status"] not in {"sent", "push_failed"}:
        return "当前任务没有可取消的魔盒指派"
    if item["stage"] in {"cancel_unknown", "cancel_interrupted"}:
        return "取消结果未知，请先人工核对，禁止盲目重复取消"
    return None


class CuttingDispatchService:
    def __init__(
        self,
        settings: Settings,
        pdm: PostgresPdmCatalogRepository | SqlServerPdmRepository,
        dispatches: DispatchRepository,
        file_source: FileSource,
        downloads: FileDownloadService | None = None,
        magic_config: MagicBoxConfigProvider | None = None,
        magic_client_factory: Callable[[MagicBoxConfig], MagicBoxClient] | None = None,
    ) -> None:
        self.settings = settings
        self.pdm = pdm
        self.dispatches = dispatches
        self.file_source = file_source
        self.downloads = downloads
        self.magic_config = magic_config
        self.magic_client_factory = magic_client_factory or (
            lambda config: MagicBoxClient(
                config,
                timeout=self.settings.magic_box_timeout,
                timezone=self.settings.timezone,
            )
        )

    def _now(self) -> str:
        return datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec="seconds")

    def processing_status(self, file_names: list[str]) -> list[PdmProcessingStatusItem]:
        return query_processing_status(
            file_names, dispatches=self.dispatches, magic_config=self.magic_config,
            client_factory=self.magic_client_factory, now=datetime.fromisoformat(self._now()),
            timeout=self.settings.magic_box_operation_timeout,
        )

    def status(self, *, include_magic: bool = True) -> dict[str, Any]:
        source_status = self.file_source.status()
        magic_status = (
            self.magic_config.public_status()
            if include_magic and self.magic_config is not None
            else {
                "configured": False,
                "gateway": None,
                "machine_ips": [],
                "message": (
                    "文件下载页无需检查魔盒配置。"
                    if not include_magic
                    else "魔盒客户端未初始化"
                ),
            }
        )
        direct = self.pdm.mode == 'sqlserver'
        real_catalog = self.pdm.has_snapshot() if isinstance(self.pdm, PostgresPdmCatalogRepository) else True
        can_download = bool(source_status["enabled"]) and real_catalog
        real_sources = real_catalog and self.file_source.mode != "mock"
        return {
            "pdm": {
                "mode": self.pdm.mode,
                "enabled": real_catalog,
                "label": "PDM 数据库直查" if direct else "PDM 同步清单" if real_catalog else "等待首次清单",
            },
            "file_source": source_status,
            "file_server": {
                "host": self.settings.file_server_host or None,
                "physical_root": self.settings.file_server_physical_root or None,
            },
            "magic_box": {**magic_status, "implemented": True},
            "can_query": True,
            "can_download": can_download,
            "can_push": include_magic and can_download and real_sources and bool(magic_status["configured"] and magic_status["machine_ips"]),
            "safe_mode": True,
        }

    @staticmethod
    def _serializable(item: dict[str, Any]) -> dict[str, Any]:
        result = dict(item)
        for key, value in item.items():
            if isinstance(value, datetime):
                result[key] = value.isoformat(timespec="seconds")
            elif isinstance(value, date):
                result[key] = value.isoformat()
            elif value is not None and (key.endswith("_id") or key in {"version", "physical_page_size"}
                                        or isinstance(value, (UUID, Decimal)) and key != "sort_sn"):
                result[key] = str(value)
        return result

    def list_projects(self, keyword: str, limit: int) -> list[dict[str, Any]]:
        return [self._serializable(item) for item in self.pdm.list_projects(keyword, limit)]

    def list_catalogs(self, project_id: str) -> dict[str, Any]:
        items = [self._serializable(item) for item in self.pdm.list_catalogs(project_id)]
        by_id = {str(item["catalog_id"]): {**item, "children": []} for item in items}
        roots: list[dict[str, Any]] = []
        for item in by_id.values():
            parent_id = item.get("parent_id")
            parent = by_id.get(str(parent_id)) if parent_id else None
            if parent:
                parent["children"].append(item)
            else:
                roots.append(item)
        flat: list[dict[str, Any]] = []

        def visit(nodes: list[dict[str, Any]], level: int) -> None:
            for node in nodes:
                children = node["children"]
                flat.append({key: value for key, value in node.items() if key != "children"} | {"level": level})
                visit(children, level + 1)

        visit(roots, 0)
        return {"items": flat, "tree": roots}

    def _file_status(self, value: Any) -> tuple[str, str]:
        cleaned = str(value or "").strip()
        if not cleaned:
            return "pending", "待派发"
        if cleaned == self.settings.file_status_failed_value:
            return "failed", self.settings.file_status_failed_value
        if cleaned == self.settings.file_status_sent_value:
            return "sent", self.settings.file_status_sent_value
        return "other", cleaned

    def _file_item(self, raw: dict[str, Any]) -> dict[str, Any]:
        item = self._serializable(raw)
        status, status_label = self._file_status(item.get("custom6"))
        file_path = str(item.get("file_path") or "").strip()
        path_error = None
        normalized_path = None
        if not str(item.get("document_no") or "").strip():
            path_error = "缺少文件名"
        elif not str(item.get("version_id") or "").strip():
            path_error = "缺少文件版本"
        elif file_path:
            try:
                normalized_path = normalize_relative_path(file_path)
            except ValueError as exc:
                path_error = str(exc)
        else:
            path_error = "未查询到文件相对路径"
        item.update({
            "status": status,
            "status_label": status_label,
            "normalized_path": normalized_path,
            "file_format": (file_suffix(item.get("document_no")) or file_suffix(file_path)).lower() or None,
            "path_available": normalized_path is not None,
            "path_error": path_error,
        })
        return item

    def search_files(self, filters, *, page, page_size, sort=()):
        rows, total = self.pdm.search_files(filters, page=page, page_size=page_size, sort=sort)
        return {"items": [self._file_item(row) for row in rows], "total": total, "page": page, "page_size": page_size}

    def list_files(self, project_id: str, *, catalog_id: str | None, status: str, keyword: str, page: int,
                   page_size: int, file_format: str = "") -> dict[str, Any]:
        rows, total = self.pdm.list_files(
            project_id, catalog_id=catalog_id, status=status, keyword=keyword,
            page=page, page_size=page_size, file_format=file_format.lower(),
        )
        items = [self._file_item(row) for row in rows]
        latest = self.dispatches.latest_for_files(
            (str(item["document_id"]), str(item.get("version_id") or "")) for item in items
        )
        for item in items:
            dispatch = latest.get((str(item["document_id"]), str(item.get("version_id") or "")))
            item["dispatch_status"] = {
                "status": dispatch["status"],
                "status_label": STATUS_LABELS.get(dispatch["status"], dispatch["status"]),
                "stage_label": STAGE_LABELS.get(dispatch["stage"], dispatch["stage"]),
            } if dispatch else None
        result = {"items": items, "total": total, "page": page, "page_size": page_size}
        if catalog_id and page == 1:
            result["file_formats"] = self.pdm.list_file_formats(project_id, catalog_id)
        return result

    def create_dispatch(
        self,
        *,
        document_id: str | None,
        download_id: str | None = None,
        expected_document_no: str | None = None,
        expected_version_id: str | None = None,
        expected_file_path: str | None = None,
        segment_name: str | None = None,
        machine_ip: str,
        material: str | None = None,
        thickness: float | None = None,
        quantity: int | None = None,
        user: dict,
    ) -> dict[str, Any]:
        selected_download = None
        if download_id:
            if self.downloads is None:
                raise CuttingDispatchError("文件下载服务未初始化")
            try:
                selected_download, _ = self.downloads.local_file(download_id)
            except DownloadError as exc:
                raise CuttingDispatchError(str(exc)) from None
            document_id = str(selected_download["document_id"])
        if not document_id:
            raise CuttingDispatchError("请选择一个系统已保存文件")
        raw_file = self.pdm.get_file(document_id)
        if raw_file is None:
            raise CuttingFileNotFoundError("PDM中未找到指定切割文件")
        file_item = self._file_item(raw_file)
        if not file_item["path_available"]:
            raise CuttingDispatchError(file_item["path_error"])
        if expected_document_no is not None and file_item["document_no"] != expected_document_no:
            raise CuttingDispatchError("PDM文件名已变化，请刷新文件清单后重新选择")
        if (selected_download is None and (expected_file_path is not None or expected_version_id is not None)
                and str(file_item.get("version_id") or "") != str(expected_version_id or "")):
            raise CuttingDispatchError("PDM文件版本已变化，请刷新文件清单后重新选择")
        if selected_download is None and expected_file_path is not None:
            try:
                expected_path = normalize_relative_path(expected_file_path)
            except ValueError as exc:
                raise CuttingDispatchError(str(exc)) from None
            if file_item["normalized_path"] != expected_path:
                raise CuttingDispatchError("PDM文件路径已变化，请刷新文件清单后重新选择")
        if selected_download is not None:
            if str(file_item.get("version_id") or "") != str(selected_download.get("version_id") or ""):
                raise CuttingDispatchError("系统已保存文件与PDM当前版本不一致，请重新选择文件后派发")
            if file_item["normalized_path"] != normalize_relative_path(selected_download["relative_path"]):
                raise CuttingDispatchError("系统已保存文件与PDM当前路径不一致，请重新保存")
        project_name = raw_file.get("project_name")
        if not project_name:
            project_name = next((project.get("project_name") for project in self.pdm.list_projects("", 100)
                                 if str(project["project_id"]) == str(file_item["project_id"])), None)
        catalog_path = build_catalog_path(self.pdm, raw_file, include_project_root=True)
        project_title = project_name or raw_file.get("ship_no")
        path_titles = [node["title"] for node in catalog_path]
        if project_title and (
            not catalog_path or catalog_path[0]["title"] != project_title or catalog_path[0].get("is_project_root") is False
        ):
            path_titles.insert(0, project_title)
        dispatch, created = self.dispatches.create_unless_active(
            {
                **file_item,
                "project_name": project_name,
                "file_location": " / ".join(path_titles) or None,
                "ship_no": str(raw_file.get("ship_no") or "").strip() or None,
                "segment_name": standard_instruction_segment(file_item["document_no"]) if segment_name is None else segment_name.strip() or None,
                "relative_path": file_item["normalized_path"],
                "machine_ip": machine_ip,
                "material": material,
                "thickness": thickness,
                "quantity": 1 if quantity is None else quantity,
                "status": "downloaded" if selected_download is not None else "ready" if self.file_source.enabled else "waiting_source",
                "stage": "file_ready" if selected_download is not None else "created",
                "source_mode": selected_download.get("source_mode", self.file_source.mode) if selected_download else self.file_source.mode,
                "is_simulation": bool(selected_download.get("is_simulation")) if selected_download else self.file_source.mode == "mock",
                "download_id": selected_download.get("download_id") if selected_download else None,
                "file_size": selected_download.get("size") if selected_download else None,
                "file_sha256": selected_download.get("sha256") if selected_download else None,
            },
            user=user,
            now=self._now(),
        )
        if not created:
            raise DuplicateDispatchError(dispatch)
        return self._decorate_dispatch(dispatch)

    def create_dispatch_batch(
        self,
        *,
        machine_ip: str,
        items: list[dict[str, Any]],
        user: dict,
    ) -> dict[str, Any]:
        """Create independent dispatch records and isolate per-file failures.

        Execution deliberately remains outside this method so the HTTP request
        returns quickly and callers can push the created records sequentially.
        """
        results: list[dict[str, Any]] = []
        for request_item in items:
            download_id = str(request_item.get("download_id") or "")
            document_id = str(request_item.get("document_id") or "")
            try:
                if request_item.get("parameter_error"):
                    raise CuttingDispatchError(request_item["parameter_error"])
                dispatch = self.create_dispatch(
                    document_id=document_id or None,
                    download_id=download_id or None,
                    expected_document_no=request_item.get("document_no"),
                    expected_version_id=request_item.get("version_id"),
                    expected_file_path=request_item.get("file_path"),
                    segment_name=(request_item["segment_name"] or "") if "segment_name" in request_item else None,
                    machine_ip=machine_ip,
                    material=request_item.get("material"),
                    thickness=request_item.get("thickness"),
                    quantity=request_item.get("quantity"),
                    user=user,
                )
                status, error = "created", None
            except DuplicateDispatchError as exc:
                status, dispatch, error = "duplicate", self._decorate_dispatch(exc.dispatch), str(exc)
            except pdm_query_errors():
                # Earlier rows may already be committed. Keep their dispatch references in the response.
                status, dispatch, error = "failed", None, PDM_QUERY_FAILURE
            except (CuttingDispatchError, ValueError) as exc:
                status, dispatch, error = "failed", None, str(exc)
            results.append({
                "download_id": download_id or None,
                "document_id": document_id or None,
                "status": status,
                "dispatch": dispatch,
                "error": error,
            })

        counts = {
            status: sum(item["status"] == status for item in results)
            for status in ("created", "duplicate", "failed")
        }
        return {
            "items": results,
            "created_count": counts["created"],
            "duplicate_count": counts["duplicate"],
            "failed_count": counts["failed"],
        }

    def receive_completion(self, *, task_identifier: str, machine_ip: str,
                           finished_at: datetime, finish_by: str) -> bool:
        matched = bool(task_identifier) and self.dispatches.record_completion(
            task_identifier=task_identifier,
            finished_at=finished_at.isoformat(timespec="seconds"), finish_by=finish_by,
            received_at=self._now(),
        )
        if not matched:
            logging.getLogger('app.services.cutting_dispatch_service').warning("魔盒完成通知未匹配本系统真实派发记录，未更新任务 task_identifier=%s machine_ip=%s",
                                              task_identifier or "[empty]", machine_ip)
        return matched

    def _decorate_dispatch(self, item: dict[str, Any]) -> dict[str, Any]:
        stage = item.get("stage") or "created"
        if item.get("processing_finished_at"):
            processing = "completed"
        elif item.get("is_simulation"):
            processing = "simulation"
        elif item.get("remote_task_id") or item["status"] == "sent":
            processing = "waiting"
        else:
            processing = "not_dispatched"
        return {
            **item,
            "processing_status": processing,
            "processing_status_label": {"completed": "已加工完成", "simulation": "模拟记录", "waiting": "未收到完成通知", "not_dispatched": "未派发"}[processing],
            "status_label": STATUS_LABELS.get(item["status"], item["status"]),
            "stage_label": STAGE_LABELS.get(stage, stage),
            "can_execute": _execution_blocker(item, self.file_source) is None,
            "can_cancel": _cancellation_blocker(item) is None,
        }

    def _sent_period(self, start_date: date | None, end_date: date | None) -> tuple[str | None, str | None]:
        if start_date is None and end_date is None:
            return None, None
        if start_date is None or end_date is None:
            raise ValueError('请同时填写开始和结束日期')
        if end_date < start_date or (end_date - start_date).days >= 366:
            raise ValueError('结束日期不能早于开始日期，查询区间最长为 366 天')
        if not 1900 <= start_date.year <= end_date.year <= 2100:
            raise ValueError('日期需在 1900—2100 年之间')
        zone = ZoneInfo(self.settings.timezone)
        return (datetime.combine(start_date, time.min, zone).isoformat(),
                datetime.combine(end_date + timedelta(days=1), time.min, zone).isoformat())

    def list_dispatches(self, *, page: int, page_size: int, start_date: date | None = None,
                        end_date: date | None = None, machine_ip: str | None = None, date_type: str = "sent") -> dict[str, Any]:
        sent_start, sent_end = self._sent_period(start_date, end_date)
        items, total = self.dispatches.list(page=page, page_size=page_size,
            sent_start=sent_start, sent_end=sent_end, machine_ip=machine_ip, date_type=date_type)
        return {"items": [self._decorate_dispatch(item) for item in items], "total": total, "page": page, "page_size": page_size}

    def dispatch_trend(self, *, start_date: date, end_date: date, machine_ip: str | None = None) -> dict[str, Any]:
        sent_start, sent_end = self._sent_period(start_date, end_date)
        assert sent_start is not None and sent_end is not None
        counts, completed, machines = self.dispatches.daily_dispatch_counts(sent_start=sent_start, sent_end=sent_end,
            timezone=self.settings.timezone, machine_ip=machine_ip)
        days = [start_date + timedelta(days=index) for index in range((end_date - start_date).days + 1)]
        return {'start_date': start_date.isoformat(), 'end_date': end_date.isoformat(),
                'timezone': self.settings.timezone, 'machine_ips': machines,
                'items': [{'date': day.isoformat(), 'sent_count': counts.get(day.isoformat(), 0),
                           'completed_count': completed.get(day.isoformat(), 0)} for day in days]}

    def get_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        item = self.dispatches.get(dispatch_id)
        if item is None:
            raise DispatchNotFoundError("派发任务不存在")
        return self._decorate_dispatch(item)

    def list_machines(self) -> dict[str, Any]:
        if self.magic_config is None:
            raise MagicBoxError("魔盒客户端未初始化", status_code=503)
        config = self.magic_config.get()
        client = self.magic_client_factory(config)
        time_status = client.sync_time()
        online = {item["machine_ip"]: item for item in client.list_machines()}
        items = []
        for ip in config.machine_ips:
            remote = online.get(ip, {})
            items.append({
                "machine_ip": ip,
                "server_name": remote.get("server_name"),
                "alive_time": remote.get("alive_time"),
                "applications": remote.get("applications", []),
                "online": ip in online,
                "configured": True,
            })
        return {"items": items, "time": time_status}

    def _transition(self, dispatch_id: str, guard: DispatchGuard, change: DispatchChange) -> dict[str, Any]:
        item = self.dispatches.transition(dispatch_id, guard, change, now=self._now())
        if item is None:
            raise DispatchConflictError("派发状态已变化，请刷新记录后重试")
        return item

    def _reject_local_selection(self, item: dict[str, Any], reason: str) -> Never:
        # A stale local selection must not block a new selection for the same version.
        # Never release an uploaded task or one claimed by another request.
        if not item.get("remote_task_id") and item["status"] != "download_failed":
            self._transition(
                item["dispatch_id"],
                DispatchGuard((item["status"],), item["stage"], item["attempt_count"]),
                DispatchChange(status="download_failed", stage="download_failed", last_error=reason),
            )
        raise DispatchConflictError(reason)

    def _current_file(self, item: dict[str, Any]) -> dict[str, Any]:
        raw_file = self.pdm.get_file(item["document_id"])
        if raw_file is None:
            raise CuttingFileNotFoundError("PDM中未找到指定切割文件")
        revision = raw_file.get("catalog_revision")
        if ((revision is not None and item["catalog_revision"] not in (NO_CATALOG_REVISION, revision))
                or raw_file.get("document_no") != item["document_no"]
                or str(raw_file.get("version_id") or "") != str(item.get("version_id") or "")
                or self._file_item(raw_file)["normalized_path"] != item["relative_path"]):
            self._reject_local_selection(item, "PDM文件名、版本或路径已变化，请刷新文件清单后重新选择")
        return raw_file

    def _prepare_local_file(self, item: dict[str, Any], user: dict, current: dict[str, Any]) -> tuple[dict[str, Any], Path]:
        if self.downloads is None:
            raise CuttingDispatchError("文件下载服务未初始化")
        if item.get("download_id"):
            try:
                _record, path = self.downloads.local_file(
                    item["download_id"], current=current, task_revision=item["catalog_revision"],
                )
                return item, path
            except DownloadSourceMismatch as exc:
                self._reject_local_selection(item, str(exc))
            except DownloadError:
                logger.debug("local dispatch file unavailable; preparing a new copy")
        if item.get("download_id") and not item.get("file_sha256"):
            self._reject_local_selection(item, "无法核实原文件内容，请刷新文件清单后重新选择")
        item = self._transition(
            item["dispatch_id"],
            DispatchGuard(statuses=(item["status"],), stage=item.get("stage"),
                attempt_count=item["attempt_count"], claim_exclusive=True),
            DispatchChange(status="downloading", stage="downloading", increment_attempt=True),
        )
        try:
            downloaded, path = self.downloads.get_or_download(
                document_id=item["document_id"],
                version_id=item.get("version_id"),
                file_path=item["relative_path"],
                user=user, current=current,
            )
        except Exception as exc:
            # A failed source lookup must not strand the task in the downloading stage.
            item = self._transition(
                item["dispatch_id"],
                DispatchGuard(statuses=("downloading",)),
                DispatchChange(status="download_failed", stage="download_failed",
                    last_error=str(exc) if isinstance(exc, DownloadError) else "文件下载或来源复核失败"),
            )
            if not isinstance(exc, DownloadError):
                raise
            self._current_file(item)
            raise CuttingDispatchError(str(exc)) from None
        if item.get("file_sha256") and item["file_sha256"] != downloaded["sha256"]:
            self._reject_local_selection(item, "重新下载的文件内容已变化，请刷新文件清单后重新选择")
        item = self._transition(
            item["dispatch_id"],
            DispatchGuard(statuses=("downloading",)),
            DispatchChange(status="downloaded", stage="file_ready",
                download=DispatchDownload(download_id=downloaded["download_id"],
                    file_size=int(downloaded["size"]), file_sha256=downloaded["sha256"],
                    catalog_revision=current.get("catalog_revision"))),
        )
        return item, path

    def _record_push_failure(self, dispatch_id: str, operation: Literal["upload", "assign"], exc: Exception) -> None:
        if isinstance(exc, MagicBoxError):
            event(logger, logging.ERROR,
                  "切割文件上传失败或结果待核对" if operation == "upload" else "派发指派失败或结果待核对",
                  error_code=f"DISPATCH_{operation.upper()}", resource_id=dispatch_id,
                  related_kind="dispatch", stage=operation, incident=True, exc_info=True)
            unknown = exc.outcome_unknown
            message = str(exc)
        else:
            unknown = True
            action = "上传" if operation == "upload" else "指派"
            message = f"{action}过程中异常退出，远端结果未知"
        self._transition(
            dispatch_id,
            DispatchGuard(statuses=("pushing",)),
            DispatchChange(status="push_failed", stage=f"{operation}_unknown" if unknown else f"{operation}_failed",
                           last_error=message),
        )

    def execute_dispatch(self, dispatch_id: str, *, user: dict, segment_name: str | None = None) -> dict[str, Any]:
        with operation_deadline(self.settings.magic_box_operation_timeout):
            return self._execute_dispatch(dispatch_id, user=user, segment_name=segment_name)

    def _execute_dispatch(self, dispatch_id: str, *, user: dict, segment_name: str | None = None) -> dict[str, Any]:
        item = self.dispatches.get(dispatch_id)
        if item is None:
            raise DispatchNotFoundError("派发任务不存在")
        if reason := _execution_blocker(item, self.file_source):
            raise DispatchConflictError(reason)
        if item.get("remote_task_id"):
            # Reassignment cannot rename an already uploaded remote task.
            stored = item.get("segment_name") or None
            if segment_name is not None and (segment_name.strip() or None) != stored:
                raise DispatchConflictError("分段名与已上传任务不一致，请核对派发记录")
        if self.magic_config is None:
            raise MagicBoxError("魔盒客户端未初始化", status_code=503)
        config = self.magic_config.get()
        if item["machine_ip"] not in config.machine_ips:
            raise DispatchConflictError("目标机床 IP 不在魔盒派发白名单中")

        ship_no = None
        local_path: Path | None = None
        uploaded_file_name = ""
        initial_attempt_count = item["attempt_count"]
        if not item.get("remote_task_id"):
            raw_file = self._current_file(item)
            ship_no = str(raw_file.get("ship_no") or "").strip() or None
            if ship_no and any(ord(char) < 32 or ord(char) == 127 for char in ship_no):
                ship_no = None
            if segment_name is None:
                segment_name = item.get("segment_name")
            segment_name = (segment_name or "").strip() or None
            if segment_name and not valid_segment(segment_name):
                raise CuttingDispatchError("分段名不能超过80字或包含控制字符")

            uploaded_file_name = _upload_name(item, ship_no, segment_name)
            item, local_path = self._prepare_local_file(item, user, raw_file)

        client = self.magic_client_factory(config)
        client.sync_time()
        # Recheck after the download, or just once before retrying an assignment.
        raw_file = self._current_file(item)
        if not item.get("remote_task_id"):
            item = self._transition(
                dispatch_id,
                DispatchGuard(statuses=(item["status"],), stage=item.get("stage"),
                    attempt_count=item["attempt_count"], claim_exclusive=True,
                    catalog_revision=raw_file.get("catalog_revision")),
                DispatchChange(status="pushing", stage="uploading",
                    increment_attempt=item["attempt_count"] == initial_attempt_count,
                    upload=DispatchUpload(ship_no=ship_no, segment_name=segment_name,
                    uploaded_file_name=uploaded_file_name)),
            )
            try:
                assert local_path is not None
                remote_id = client.upload_task(
                    task_identifier=item["task_identifier"],
                    task_name=uploaded_file_name,
                    file_path=local_path,
                    file_sha256=item["file_sha256"],
                    material=item.get("material"),
                    thickness=item.get("thickness"),
                    count=int(item["quantity"]),
                )
            except Exception as exc:
                self._record_push_failure(dispatch_id, "upload", exc)
                raise
            item = self._transition(
                dispatch_id,
                DispatchGuard(statuses=("pushing",)),
                DispatchChange(status="pushing", stage="uploaded", remote_task_id=remote_id),
            )

            if self.pdm.mode == "sqlserver":
                # The external database cannot participate in the local publication lock.
                try:
                    self._current_file(item)
                except Exception:
                    self._transition(
                        dispatch_id, DispatchGuard(("pushing",), stage="uploaded", attempt_count=item["attempt_count"]),
                        DispatchChange(status="push_failed", stage="assign_failed", last_error="指派前文件复核失败，未指派"),
                    )
                    raise
        item = self._transition(
            dispatch_id,
            DispatchGuard(statuses=(item["status"],), stage=item.get("stage"),
                attempt_count=item["attempt_count"], claim_exclusive=True,
                catalog_revision=raw_file.get("catalog_revision")),
            DispatchChange(status="pushing", stage="assigning",
                increment_attempt=item["status"] == "push_failed"),
        )
        try:
            client.assign_task(task_identifier=item["task_identifier"], machine_ip=item["machine_ip"])
        except Exception as exc:
            self._record_push_failure(dispatch_id, "assign", exc)
            raise
        item = self._transition(
            dispatch_id,
            DispatchGuard(statuses=("pushing",)),
            DispatchChange(status="sent", stage="complete"),
        )
        event(logger, logging.INFO, '切割文件派发完成', error_code='DISPATCH_SENT',
              resource_id=dispatch_id, related_kind='dispatch', stage='complete')
        result = self._decorate_dispatch(item)
        if self.downloads is not None and item.get("download_id"):
            result["local_file_cleanup"] = self.downloads.delete_after_push(
                item["download_id"],
                dispatch_id=dispatch_id,
            )
        return result

    def cancel_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        with operation_deadline(self.settings.magic_box_operation_timeout):
            return self._cancel_dispatch(dispatch_id)

    def _cancel_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        item = self.dispatches.get(dispatch_id)
        if item is None:
            raise DispatchNotFoundError("派发任务不存在")
        if reason := _cancellation_blocker(item):
            raise DispatchConflictError(reason)
        if self.magic_config is None:
            raise MagicBoxError("魔盒客户端未初始化", status_code=503)
        config = self.magic_config.get()
        client = self.magic_client_factory(config)
        client.sync_time()
        previous_status, previous_stage = item["status"], item["stage"]
        item = self._transition(
            dispatch_id,
            DispatchGuard(statuses=(previous_status,), stage=previous_stage,
                attempt_count=item["attempt_count"]),
            DispatchChange(status="pushing", stage="cancelling", increment_attempt=True),
        )
        try:
            client.cancel_assignment(task_identifier=item["task_identifier"])
        except MagicBoxError as exc:
            self._transition(
                dispatch_id,
                DispatchGuard(statuses=("pushing",)),
                DispatchChange(status="push_failed" if exc.outcome_unknown else previous_status,
                    stage="cancel_unknown" if exc.outcome_unknown else previous_stage,
                    last_error=str(exc)),
            )
            raise
        except Exception:
            self._transition(
                dispatch_id,
                DispatchGuard(statuses=("pushing",)),
                DispatchChange(status="push_failed", stage="cancel_unknown",
                    last_error="取消过程中异常退出，远端结果未知"),
            )
            raise
        item = self._transition(
            dispatch_id,
            DispatchGuard(statuses=("pushing",)),
            DispatchChange(status="cancelled", stage="cancelled"),
        )
        return self._decorate_dispatch(item)
