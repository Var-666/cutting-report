from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
import re
import logging
from typing import Any, Callable
from zoneinfo import ZoneInfo


from app.core.operations_logging import event
from app.config import Settings
from app.modules.cutting.dispatch_repository import DispatchRepository, dispatch_retry_safe
from app.modules.cutting.contracts import PdmProcessingStatusItem
from app.modules.cutting.processing_status import query_processing_status
from app.database.pdm import PdmRepository
from app.services.file_download_service import DownloadError, FileDownloadService, build_catalog_path, safe_component
from app.services.file_source import FileSource, normalize_relative_path
from app.services.magic_box_service import (
    MagicBoxClient,
    MagicBoxConfig,
    MagicBoxConfigProvider,
    MagicBoxError,
)
from app.core.report_deadline import operation_deadline


# Persisted operations incident fingerprints include the logger name.
logger = logging.getLogger('app.services.cutting_dispatch_service')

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

PUSH_FILE_SUFFIXES = frozenset({".gen", ".txt"})
STANDARD_INSTRUCTION_NAME = re.compile(
    r"^[PSWLZ](?P<segment>[A-Z0-9]*?[A-Z])(?P<thickness>\d{3})(?P<material>.{2})",
    re.IGNORECASE,
)


def standard_instruction_parameters(filename: str) -> tuple[str, float] | None:
    basename = str(filename).strip().replace("\\", "/").split("/")[-1]
    stem, separator, extension = basename.rpartition(".")
    if separator and extension.lower() not in {"gen", "txt"}:
        return None
    # Only the parameter prefix matters; product codes and suffixes are ignored.
    match = STANDARD_INSTRUCTION_NAME.match(stem if separator else basename)
    if match is None:
        return None
    thickness = int(match.group("thickness")) / 10
    if thickness <= 0:
        return None
    return match.group("material"), thickness


def standard_instruction_segment(filename: str) -> str | None:
    basename = str(filename).strip().replace("\\", "/").split("/")[-1]
    if standard_instruction_parameters(basename) is None:
        return None
    return STANDARD_INSTRUCTION_NAME.match(basename).group("segment").upper()


def magic_box_upload_name(ship_no: str, segment: str, version: str, filename: str) -> str:
    label = f"V{version[1:]}" if len(version) > 1 and version[0].lower() == "v" else f"V{version}"
    prefix = "_".join(safe_component(part, 255) for part in (ship_no, segment, label))
    name = f"{prefix}_{filename}"
    if len(name.encode("utf-8")) > 255:
        raise CuttingDispatchError("魔盒上传文件名超过255字节，请缩短船号、分段或文件名")
    return name


class CuttingDispatchService:
    def __init__(
        self,
        settings: Settings,
        pdm: PdmRepository,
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
        real_catalog = self.pdm.mode in {"sqlserver", "postgres"}
        can_download = bool(source_status["enabled"]) and (self.file_source.mode != "http" or real_catalog)
        real_sources = real_catalog and self.file_source.mode != "mock"
        return {
            "pdm": {
                "mode": self.pdm.mode,
                "enabled": real_catalog,
                "label": {"sqlserver": "PDM SQL Server", "postgres": "PDM 推送清单"}.get(self.pdm.mode, "模拟PDM数据"),
            },
            "file_source": source_status,
            "file_server": {
                "host": self.settings.file_server_host or None,
                "physical_root": self.settings.file_server_physical_root or None,
            },
            "magic_box": {**magic_status, "implemented": True},
            "can_query": True,
            "can_download": can_download,
            "can_push": include_magic and can_download and real_sources and bool(magic_status["configured"]),
            "safe_mode": True,
        }

    @staticmethod
    def _serializable(item: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value.isoformat(timespec="seconds") if hasattr(value, "isoformat") else value
            for key, value in item.items()
        }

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
        if file_path:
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
            "path_available": normalized_path is not None,
            "path_error": path_error,
        })
        return item

    def search_files(self, filters, *, page, page_size, sort=()):
        rows, total = self.pdm.search_files(filters, page=page, page_size=page_size, sort=sort)
        return {"items": [self._file_item(row) for row in rows], "total": total, "page": page, "page_size": page_size}

    def list_files(self, project_id: str, *, catalog_id: str | None, status: str, keyword: str, page: int, page_size: int) -> dict[str, Any]:
        rows, total = self.pdm.list_files(project_id, catalog_id=catalog_id, status=status, keyword=keyword, page=page, page_size=page_size)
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
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def create_dispatch(
        self,
        *,
        document_id: str | None,
        download_id: str | None = None,
        expected_version_id: str | None = None,
        expected_file_path: str | None = None,
        name_check_confirmed: bool = False,
        enforce_name_check: bool = False,
        machine_ip: str,
        material: str | None,
        thickness: float | None,
        quantity: int,
        user: dict,
    ) -> dict[str, Any]:
        selected_download = None
        if download_id:
            if self.downloads is None:
                raise CuttingDispatchError("文件下载服务未初始化")
            try:
                selected_download, local_path = self.downloads.local_file(download_id)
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
        if selected_download is None and expected_file_path is not None:
            if str(file_item.get("version_id") or "") != str(expected_version_id or ""):
                raise CuttingDispatchError("PDM文件版本已变化，请刷新文件清单后重新选择")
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
        physical_suffix = (local_path if selected_download is not None else Path(file_item["normalized_path"])).suffix.lower()
        document_suffix = Path(str(file_item["document_no"])).suffix.lower()
        if physical_suffix not in PUSH_FILE_SUFFIXES and document_suffix not in PUSH_FILE_SUFFIXES:
            raise CuttingDispatchError("当前只允许创建.GEN或.TXT文件派发任务")
        if enforce_name_check:
            if not str(material or "").strip() or thickness is None or float(thickness) <= 0:
                raise CuttingDispatchError("请先填写有效的材质和板厚")
            standard = standard_instruction_parameters(str(file_item["document_no"]))
            if standard is None and not name_check_confirmed:
                raise CuttingDispatchError("非标准文件名必须人工核对材质、板厚和数量后确认")
            if standard is not None:
                material_matches = str(material).strip().casefold() == standard[0].casefold()
                thickness_matches = abs(float(thickness) - standard[1]) < 0.000001
                if not (material_matches and thickness_matches) and not name_check_confirmed:
                    raise CuttingDispatchError("加工参数与标准文件名不一致，必须人工核对后确认")
        project = next((item for item in self.pdm.list_projects("", 100) if str(item["project_id"]) == str(file_item["project_id"])), None)
        project_name = raw_file.get("project_name") or (project.get("project_name") if project else None)
        path_titles = [node["title"] for node in build_catalog_path(self.pdm, raw_file)]
        project_title = project_name or raw_file.get("ship_no")
        if project_title and (not path_titles or path_titles[0] != project_title):
            path_titles.insert(0, project_title)
        dispatch, created = self.dispatches.create_unless_active(
            {
                **file_item,
                "project_name": project_name,
                "file_location": " / ".join(path_titles) or None,
                "ship_no": str(raw_file.get("ship_no") or "").strip() or None,
                "segment_name": standard_instruction_segment(file_item["document_no"]),
                "relative_path": file_item["normalized_path"],
                "machine_ip": machine_ip,
                "material": material,
                "thickness": thickness,
                "quantity": quantity,
                "status": "downloaded" if selected_download is not None else "ready" if self.file_source.enabled else "waiting_source",
                "stage": "file_ready" if selected_download is not None else "created",
                "source_mode": selected_download.get("source_mode", self.file_source.mode) if selected_download else self.file_source.mode,
                "is_simulation": bool(selected_download.get("is_simulation")) if selected_download else self.pdm.mode == "mock" or self.file_source.mode == "mock",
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
                dispatch = self.create_dispatch(
                    document_id=document_id or None,
                    download_id=download_id or None,
                    expected_version_id=request_item.get("version_id"),
                    expected_file_path=request_item.get("file_path"),
                    name_check_confirmed=bool(request_item.get("name_check_confirmed")),
                    enforce_name_check=True,
                    machine_ip=machine_ip,
                    material=request_item.get("material"),
                    thickness=request_item.get("thickness"),
                    quantity=int(request_item.get("quantity") or 0),
                    user=user,
                )
                results.append(
                    {
                        "download_id": download_id or None,
                        "document_id": document_id or None,
                        "status": "created",
                        "dispatch": dispatch,
                        "error": None,
                    }
                )
            except DuplicateDispatchError as exc:
                results.append(
                    {
                        "download_id": download_id or None,
                        "document_id": document_id or None,
                        "status": "duplicate",
                        "dispatch": self._decorate_dispatch(exc.dispatch),
                        "error": str(exc),
                    }
                )
            except (CuttingDispatchError, ValueError) as exc:
                results.append(
                    {
                        "download_id": download_id or None,
                        "document_id": document_id or None,
                        "status": "failed",
                        "dispatch": None,
                        "error": str(exc),
                    }
                )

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

    @staticmethod
    def _decorate_dispatch(item: dict[str, Any]) -> dict[str, Any]:
        stage = item.get("stage") or "created"
        remote_id = bool(item.get("remote_task_id"))
        if item.get("processing_finished_at"):
            processing = "completed"
        elif item.get("is_simulation"):
            processing = "simulation"
        elif remote_id or item["status"] == "sent":
            processing = "waiting"
        else:
            processing = "not_dispatched"
        return {
            **item,
            "processing_status": processing,
            "processing_status_label": {"completed": "已加工完成", "simulation": "模拟记录", "waiting": "未收到完成通知", "not_dispatched": "未派发"}[processing],
            "segment_name": item.get("segment_name") or standard_instruction_segment(item["document_no"]),
            "status_label": STATUS_LABELS.get(item["status"], item["status"]),
            "stage_label": STAGE_LABELS.get(stage, stage),
            "can_execute": item["status"] in {"ready", "downloaded", "download_failed"}
            or dispatch_retry_safe(item),
            "can_cancel": remote_id and item["status"] in {"sent", "push_failed"}
            and stage not in {"cancel_unknown", "cancel_interrupted"},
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

    def _transition(self, dispatch_id: str, **kwargs) -> dict[str, Any]:
        item = self.dispatches.transition(dispatch_id, **kwargs)
        if item is None:
            raise DispatchConflictError("派发状态已变化，请刷新记录后重试")
        return item

    def _prepare_local_file(self, item: dict[str, Any], user: dict) -> tuple[dict[str, Any], Path]:
        if self.downloads is None:
            raise CuttingDispatchError("文件下载服务未初始化")
        if item.get("download_id"):
            try:
                _record, path = self.downloads.local_file(item["download_id"])
                return item, path
            except DownloadError:
                pass
        item = self._transition(
            item["dispatch_id"], expected={item["status"]},
            expected_stage=item.get("stage"), expected_attempt_count=item["attempt_count"],
            status="downloading", stage="downloading", increment_attempt=True,
            claim_exclusive=True, now=self._now(),
        )
        try:
            downloaded, path = self.downloads.get_or_download(
                document_id=item["document_id"],
                version_id=item.get("version_id"),
                file_path=item["relative_path"],
                user=user,
            )
        except DownloadError as exc:
            self._transition(item["dispatch_id"], expected={"downloading"}, status="download_failed", stage="download_failed", last_error=str(exc), now=self._now())
            raise CuttingDispatchError(str(exc)) from None
        item = self._transition(
            item["dispatch_id"], expected={"downloading"}, status="downloaded", stage="file_ready",
            download_id=downloaded["download_id"], file_size=int(downloaded["size"]),
            file_sha256=downloaded["sha256"], now=self._now(),
        )
        return item, path

    def execute_dispatch(self, dispatch_id: str, *, user: dict, segment_name: str | None = None) -> dict[str, Any]:
        with operation_deadline(self.settings.magic_box_operation_timeout):
            return self._execute_dispatch(dispatch_id, user=user, segment_name=segment_name)

    def _execute_dispatch(self, dispatch_id: str, *, user: dict, segment_name: str | None = None) -> dict[str, Any]:
        item = self.dispatches.get(dispatch_id)
        if item is None:
            raise DispatchNotFoundError("派发任务不存在")
        if item["status"] == "waiting_source":
            raise DispatchConflictError("文件下载服务尚未可用")
        if item.get("is_simulation"):
            raise DispatchConflictError("模拟PDM或模拟文件不允许推送到真实魔盒")
        if item["status"] in {"sent", "cancelled", "downloading", "pushing"}:
            raise DispatchConflictError(f"当前状态“{STATUS_LABELS[item['status']]}”不允许再次推送")
        if item["status"] == "push_failed" and item.get("stage") == "upload_unknown":
            raise DispatchConflictError("上次上传结果未知，请先在魔盒中按任务标识核对，禁止盲目重复上传")
        if item["status"] == "push_failed" and not dispatch_retry_safe(item):
            raise DispatchConflictError("远端执行结果尚未确认，请先人工核对，禁止盲目重复执行")
        if self.magic_config is None:
            raise MagicBoxError("魔盒客户端未初始化", status_code=503)
        config = self.magic_config.get()
        if item["machine_ip"] not in config.machine_ips:
            raise DispatchConflictError("目标机床不在SYS_CONFIG的CUTTER01_IP/CUTTER02_IP白名单中")

        ship_no = ""
        raw_file = None
        if not item.get("remote_task_id") or self.pdm.mode == "postgres":
            raw_file = self.pdm.get_file(item["document_id"])
            if raw_file is None:
                raise CuttingFileNotFoundError("PDM中未找到指定切割文件")
            if self.pdm.mode == "postgres" and (
                raw_file["version_id"] != item["version_id"] or raw_file["file_path"] != item["relative_path"]
            ):
                raise DispatchConflictError("PDM文件版本或路径已变化，请刷新文件清单后重新选择")
        if not item.get("remote_task_id"):
            assert raw_file is not None
            ship_no = str(raw_file.get("ship_no") or "").strip()
            if not ship_no or any(ord(char) < 32 or ord(char) == 127 for char in ship_no):
                raise CuttingDispatchError("未查询到有效船号，请先核对项目船号后再推送")
            segment_name = standard_instruction_segment(item["document_no"]) or str(segment_name or "").strip()
            if not segment_name:
                raise CuttingDispatchError("非标准文件名缺少分段名，请重新选择文件并在派发确认中补齐分段")
            if len(segment_name) > 80 or any(ord(char) < 32 or ord(char) == 127 for char in segment_name):
                raise CuttingDispatchError("分段名不能超过80字或包含控制字符")

        local_path: Path | None = None
        uploaded_file_name = ""
        initial_attempt_count = item["attempt_count"]
        if not item.get("remote_task_id"):
            item, local_path = self._prepare_local_file(item, user)
            version = str(item.get("version") or "").strip() or str(item.get("version_id") or "").strip() or "0"
            assert segment_name is not None
            uploaded_file_name = magic_box_upload_name(ship_no, segment_name, version, local_path.name)

        client = self.magic_client_factory(config)
        client.sync_time()
        if not item.get("remote_task_id"):
            item = self._transition(
                dispatch_id, expected={item["status"]},
                expected_stage=item.get("stage"), expected_attempt_count=item["attempt_count"],
                status="pushing", stage="uploading",
                ship_no=ship_no, segment_name=segment_name,
                uploaded_file_name=uploaded_file_name,
                increment_attempt=item["attempt_count"] == initial_attempt_count,
                require_catalog_version=self.pdm.mode == "postgres",
                claim_exclusive=True, now=self._now(),
            )
            try:
                assert local_path is not None
                remote_id = client.upload_task(
                    task_identifier=item["task_identifier"],
                    task_name=uploaded_file_name,
                    file_path=local_path,
                    material=item.get("material"),
                    thickness=item.get("thickness"),
                    count=int(item["quantity"]),
                )
            except MagicBoxError as exc:
                event(logger, logging.ERROR, '切割文件上传失败或结果待核对', error_code='DISPATCH_UPLOAD',
                      resource_id=dispatch_id, related_kind='dispatch', stage='upload', incident=True, exc_info=True)
                self._transition(dispatch_id, expected={"pushing"}, status="push_failed", stage="upload_unknown" if exc.outcome_unknown else "upload_failed", last_error=str(exc), now=self._now())
                raise
            except Exception:
                self._transition(dispatch_id, expected={"pushing"}, status="push_failed", stage="upload_unknown", last_error="上传过程中异常退出，远端结果未知", now=self._now())
                raise
            item = self._transition(dispatch_id, expected={"pushing"}, status="pushing", stage="uploaded", remote_task_id=remote_id, now=self._now())

        item = self._transition(
            dispatch_id, expected={item["status"]},
            expected_stage=item.get("stage"), expected_attempt_count=item["attempt_count"],
            status="pushing", stage="assigning",
            require_catalog_version=self.pdm.mode == "postgres",
            increment_attempt=item["status"] == "push_failed", claim_exclusive=True, now=self._now(),
        )
        try:
            client.assign_task(task_identifier=item["task_identifier"], machine_ip=item["machine_ip"])
        except MagicBoxError as exc:
            event(logger, logging.ERROR, '派发指派失败或结果待核对', error_code='DISPATCH_ASSIGN',
                  resource_id=dispatch_id, related_kind='dispatch', stage='assign', incident=True, exc_info=True)
            self._transition(dispatch_id, expected={"pushing"}, status="push_failed", stage="assign_unknown" if exc.outcome_unknown else "assign_failed", last_error=str(exc), now=self._now())
            raise
        except Exception:
            self._transition(dispatch_id, expected={"pushing"}, status="push_failed", stage="assign_unknown", last_error="指派过程中异常退出，远端结果未知", now=self._now())
            raise
        item = self._transition(dispatch_id, expected={"pushing"}, status="sent", stage="complete", now=self._now())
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
        if not item.get("remote_task_id") or item["status"] not in {"sent", "push_failed"}:
            raise DispatchConflictError("当前任务没有可取消的魔盒指派")
        if item.get("stage") in {"cancel_unknown", "cancel_interrupted"}:
            raise DispatchConflictError("取消结果未知，请先人工核对，禁止盲目重复取消")
        if self.magic_config is None:
            raise MagicBoxError("魔盒客户端未初始化", status_code=503)
        config = self.magic_config.get()
        client = self.magic_client_factory(config)
        client.sync_time()
        previous_status, previous_stage = item["status"], item.get("stage")
        item = self._transition(
            dispatch_id, expected={previous_status}, expected_stage=previous_stage,
            expected_attempt_count=item["attempt_count"], status="pushing",
            stage="cancelling", increment_attempt=True, now=self._now(),
        )
        try:
            client.cancel_assignment(task_identifier=item["task_identifier"])
        except MagicBoxError as exc:
            self._transition(dispatch_id, expected={"pushing"},
                status="push_failed" if exc.outcome_unknown else previous_status,
                stage="cancel_unknown" if exc.outcome_unknown else previous_stage,
                last_error=str(exc), now=self._now())
            raise
        except Exception:
            self._transition(dispatch_id, expected={"pushing"}, status="push_failed",
                stage="cancel_unknown", last_error="取消过程中异常退出，远端结果未知", now=self._now())
            raise
        item = self._transition(dispatch_id, expected={"pushing"}, status="cancelled", stage="cancelled", now=self._now())
        return self._decorate_dispatch(item)
