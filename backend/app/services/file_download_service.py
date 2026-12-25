from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path, PurePosixPath
import re
import threading
import unicodedata
from typing import BinaryIO
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.core.process_lock import FileLock
from app.core.file_names import file_suffix, fit_file_name
from app.database.sqlserver import sqlserver_driver_errors
from app.services.file_source import FileSourceError, normalize_relative_path


logger = logging.getLogger(__name__)


class DownloadError(RuntimeError):
    def __init__(self, message, status_code=422, download_id=None):
        super().__init__(message)
        self.status_code = status_code
        self.download_id = download_id


class DownloadSourceMismatch(DownloadError):
    def __init__(self) -> None:
        super().__init__("保存文件的来源已变化或无法核实，请从当前来源重新选择文件", 409)


def safe_component(value: str) -> str:
    cleaned = "".join(char for char in str(value) if unicodedata.category(char) not in {"Cc", "Cf"})
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", cleaned).strip(" .")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", cleaned, re.I):
        cleaned = "_" + cleaned
    return cleaned or "未命名"


def download_filename(document_no, version, relative_path):
    original = PurePosixPath(normalize_relative_path(relative_path)).name
    source_name = (document_no or original).rstrip()
    title = safe_component(source_name)
    if not file_suffix(source_name) or not file_suffix(title):
        title += file_suffix(safe_component(original)) or ".bin"
    try:
        return fit_file_name(title, 240)
    except ValueError as exc:
        raise DownloadError(str(exc)) from None


def build_catalog_path(pdm, raw, *, include_project_root=False):
    project_id = str(raw.get("project_id") or "")
    catalog_id = str(raw.get("catalog_id") or "")
    fallback = [{
        "catalog_id": catalog_id,
        "parent_id": str(raw.get("catalog_parent_id") or "") or None,
        "title": str(raw.get("catalog_title") or "未分类"),
        "catalog_type": raw.get("catalog_type"),
    }] if catalog_id else []
    if not project_id or not catalog_id:
        return fallback
    try:
        catalogs = pdm.list_catalogs(project_id)
    except (OSError, RuntimeError, *sqlserver_driver_errors()):
        return fallback
    by_id = {str(item.get("catalog_id") or ""): item for item in catalogs}
    current = by_id.get(catalog_id)
    if current is None:
        return fallback
    path = []
    seen = set()
    while current:
        current_id = str(current.get("catalog_id") or "")
        if not current_id or current_id in seen:
            break
        seen.add(current_id)
        path.append({
            "catalog_id": current_id,
            "parent_id": str(current.get("parent_id") or "") or None,
            "title": str(current.get("title") or "未分类"),
            "catalog_type": current.get("catalog_type"),
        })
        if include_project_root and "is_project_root" in current:
            path[-1]["is_project_root"] = current["is_project_root"]
        current = by_id.get(str(current.get("parent_id") or ""))
    return list(reversed(path)) or fallback


def _program_digest(stream: BinaryIO, *, http: bool) -> str:
    digest = hashlib.sha256()
    prefix = bytearray()
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
        if not prefix:
            chunk = chunk.removeprefix(b"\xef\xbb\xbf").lstrip()
        if len(prefix) <= 65536:
            prefix.extend(chunk[:65537 - len(prefix)])
    if not prefix:
        raise FileSourceError("文件内容为空白")
    if http:
        header = re.sub(rb"<!--.*?-->", b"", prefix, flags=re.S).lstrip() if prefix.startswith(b"<!--") else prefix
        if re.match(rb"<(?:!doctype\s+html|html|head|body|form)\b", header, re.I):
            raise FileSourceError("文件服务返回了 HTML 页面，不是切割文件")
        if len(prefix) <= 65536 and prefix.startswith(b"{"):
            try:
                body = json.loads(prefix)
            except (ValueError, UnicodeError):
                body = None
            if isinstance(body, dict):
                fields = {key.casefold(): value for key, value in body.items()}
                if (any(fields.get(key) is False for key in ("success", "issuccess", "ok"))
                        or fields.get("error") or fields.get("errors")
                        or (fields.get("message") and not any(fields.get(key) is True
                            for key in ("success", "issuccess", "ok")))):
                    raise FileSourceError("文件服务返回了错误信息，未保存为有效文件")
    return digest.hexdigest()


class FileDownloadService:
    def __init__(self, settings, repository, pdm, source, *, database_identity: str = ""):
        self.database_identity = database_identity
        self.settings, self.repository, self.pdm, self.source = settings, repository, pdm, source
        self._slots = threading.BoundedSemaphore(2)
        self._cleanup_lock = threading.Lock()
        self._cleanup_path = settings.data_dir / ".coordination" / "download-cleanup.lock"

    def _source_identity(self, revision: int | None, mode: str | None = None) -> str:
        endpoint = ""
        if self.source.mode == "http":
            endpoint = self.settings.file_http_base_url.rstrip("/")
        elif self.source.mode == "local":
            endpoint = str(self.source.root)
        scope = (mode or self.pdm.mode, self.database_identity, self.source.mode, endpoint)
        if revision is not None:
            return hashlib.sha256(json.dumps((*scope, revision)).encode()).hexdigest()
        return hashlib.sha256(json.dumps(scope).encode()).hexdigest()

    def now(self):
        return datetime.now(ZoneInfo(self.settings.timezone)).isoformat(timespec="seconds")

    def _path(self, item):
        root = self.settings.cutting_downloads_dir.resolve()
        path = root / item["download_id"] / item["filename"]
        if (not re.fullmatch(r"dl_[a-f0-9]{32}", item["download_id"])
                or Path(item["filename"]).name != item["filename"]
                or "\\" in item["filename"]
                or path.parent.is_symlink()
                or not path.resolve().is_relative_to(root)):
            raise DownloadError("系统文件路径校验失败", 409)
        return path

    def public(self, item):
        result = dict(item)
        result.pop("source_identity", None)
        result["status_label"] = {"downloading": "下载中", "downloaded": "已下载", "failed": "下载失败"}[item["status"]]
        result["storage_path"] = f"data/cutting-downloads/{item['download_id']}/{item['filename']}"
        if item.get("file_deleted_at"):
            result["available"] = False
            if item.get("cleanup_reason") == "pushed":
                result["status_label"] = "已推送清理"
                result["error"] = "文件已在推送成功后从系统删除；需要时可重新保存"
            else:
                retention_days = item.get(
                    "cleanup_retention_days",
                    self.settings.file_download_retention_days,
                )
                result["status_label"] = "已自动清理"
                result["error"] = (
                    f"文件已超过{retention_days}天保留期，"
                    "系统已自动删除；需要时请重新保存"
                )
        else:
            result["available"] = item["status"] == "downloaded" and self._path(item).is_file()
        if item["status"] == "downloaded" and not result["available"] and not item.get("file_deleted_at"):
            result["status_label"] = "系统文件丢失"
            result["error"] = "记录仍在，但系统文件已不存在，请重新保存"
        return result

    def download(self, *, document_id, version_id, file_path, user, current=None):
        raw = current if current is not None else self.pdm.get_file(document_id)
        if raw is None:
            raise DownloadError("未找到对应文档", 404)
        if str(raw.get("version_id") or "") != str(version_id or ""):
            raise DownloadError("文档版本已变化，请刷新文件清单后重新选择", 409)
        try:
            actual = normalize_relative_path(str(raw.get("file_path") or ""))
            expected = normalize_relative_path(file_path)
        except ValueError as exc:
            raise DownloadError(str(exc)) from None
        if actual != expected:
            raise DownloadError("文档文件路径已变化，请刷新文件清单后重新选择", 409)
        if self.source.mode == "http" and self.pdm.mode not in {"postgres", "sqlserver"}:
            raise DownloadError("未绑定有效的切割文件库或本地清单")
        if not self.source.status()["enabled"]:
            raise DownloadError("文件来源未启用或配置无效，请先配置下载服务", 503)
        if not self._slots.acquire(blocking=False):
            raise DownloadError("当前已有两个下载进行中，请稍后重试", 429)
        partial = None
        completed = None
        recorded = False
        try:
            version = raw.get("version") or raw.get("physical_version_no")
            item = {
                "download_id": "dl_" + uuid4().hex, "document_id": str(raw["document_id"]),
                "version_id": str(raw.get("version_id") or ""), "version": str(version or "未标注"),
                "document_no": str(raw.get("document_no") or ""), "relative_path": actual,
                "project_id": str(raw.get("project_id") or ""),
                "project_name": str(raw.get("project_name") or ""),
                "ship_no": str(raw.get("ship_no") or ""),
                "catalog_id": str(raw.get("catalog_id") or ""),
                "catalog_title": str(raw.get("catalog_title") or ""),
                "catalog_path": build_catalog_path(self.pdm, raw),
                "pbs_info": str(raw.get("pbs_info") or ""),
                "filename": download_filename(raw.get("document_no"), version, actual),
                "source_identity": self._source_identity(raw.get("catalog_revision", 0)),
                "source_mode": self.source.mode, "is_simulation": self.pdm.mode == "mock" or self.source.mode == "mock",
                "created_by_name": user["display_name"], "created_by_id": user["user_id"],
                "created_at": self.now(), "updated_at": self.now(), "status": "downloading",
                "size": None, "sha256": None, "error": None,
            }
            self.repository.save(item)
            recorded = True
            target = self._path(item)
            target.parent.mkdir(parents=True, exist_ok=False)
            partial = target.with_name(target.name + ".part")
            self.source.download(actual, partial)
            size = partial.stat().st_size
            if not 0 < size <= self.settings.file_download_max_bytes:
                raise FileSourceError("文件为空或超过允许的下载大小")
            with partial.open("rb") as stream:
                digest = _program_digest(stream, http=self.source.mode == "http")
            # Each attempt has its own UUID directory. Existing versions are never overwritten.
            partial.replace(target)
            completed = target
            downloaded_at = self.now()
            item.update(
                status="downloaded",
                size=size,
                sha256=digest,
                downloaded_at=downloaded_at,
                updated_at=downloaded_at,
            )
            self.repository.save(item)
            return self.public(item)
        except (FileSourceError, OSError) as exc:
            message = str(exc) if isinstance(exc, FileSourceError) else "系统文件保存失败，请检查可用空间与目录权限"
            if recorded:
                item.update(status="failed", error=message, updated_at=self.now())
                self.repository.save(item)
            raise DownloadError(message, 502, item["download_id"] if recorded else None) from None
        finally:
            try:
                if partial is not None:
                    partial.unlink(missing_ok=True)
                # Retain a completed file if metadata persistence fails, for recovery.
                if partial is not None and completed is None:
                    partial.parent.rmdir()
            except OSError:
                logger.debug("temporary download cleanup failed")
            finally:
                self._slots.release()

    def get_or_download(self, *, document_id, version_id, file_path, user, current=None):
        """Reuse a verified exact-version file, otherwise create a new download."""
        try:
            normalized = normalize_relative_path(file_path)
        except ValueError as exc:
            raise DownloadError(str(exc)) from None
        if current is None:
            current = self.pdm.get_file(document_id)
        if current is None:
            raise DownloadError("未找到对应文档", 404)
        existing = self.repository.find_latest(
            document_id, version_id, normalized, self._source_identity(current.get("catalog_revision", 0))
        )
        if existing is not None:
            try:
                item, path = self.local_file(existing["download_id"], current=current)
                return self.public(item), path
            except DownloadError:
                # Keep history immutable and replace an invalid local copy with a
                # new UUID download.
                logger.debug("stored download failed validation; fetching a new copy")
        item = self.download(
            document_id=document_id,
            version_id=version_id,
            file_path=normalized,
            user=user, current=current,
        )
        _stored, path = self.local_file(item["download_id"], current=current)
        return item, path

    def local_file(self, download_id, *, current=None, task_revision=None):
        item = self.repository.get(download_id)
        if item is None:
            raise DownloadError("下载记录不存在", 404)
        simulation = self.pdm.mode == "mock" or self.source.mode == "mock"
        if (not simulation and item.get("is_simulation") is False
                and (not item.get("source_identity") or item["source_identity"] == self._source_identity(None))):
            raise DownloadError("历史文件缺少来源或修订标识，需重新下载核对", 409)
        if current is None:
            current = self.pdm.get_file(item["document_id"])
        if current is None or str(current["document_id"]) != item["document_id"]:
            raise DownloadSourceMismatch()
        try:
            path = normalize_relative_path(str(current.get("file_path") or ""))
        except ValueError:
            raise DownloadSourceMismatch() from None
        identities = {self._source_identity(current.get("catalog_revision", 0))}
        if task_revision is not None:
            # A pinned copy can outlive a query switch. Keep the file server and digest checks.
            if self.pdm.mode == "sqlserver":
                identities.add(self._source_identity(task_revision, "postgres"))
            elif self.pdm.mode == "postgres":
                identities.add(self._source_identity(0, "sqlserver"))
        if (item.get("source_identity") not in identities
                or str(current.get("version_id") or "") != str(item.get("version_id") or "")
                or path != item["relative_path"]
                or item.get("source_mode") != self.source.mode
                or item.get("is_simulation") != simulation):
            raise DownloadSourceMismatch()
        if item["status"] != "downloaded":
            raise DownloadError("该文件尚未成功下载", 409)
        if item.get("file_deleted_at"):
            if item.get("cleanup_reason") == "pushed":
                raise DownloadError("文件已在推送成功后删除，请重新保存", 404)
            retention_days = item.get(
                "cleanup_retention_days",
                self.settings.file_download_retention_days,
            )
            raise DownloadError(
                f"文件已超过{retention_days}天保留期，请重新保存",
                404,
            )
        path = self._path(item)
        try:
            if path.stat().st_size != item["size"]:
                raise DownloadError("系统文件大小发生变化，请重新保存", 409)
            with path.open("rb") as stream:
                digest = _program_digest(stream, http=self.source.mode == "http")
            if digest != item["sha256"]:
                raise DownloadError("系统文件内容校验失败，请重新保存", 409)
        except FileSourceError as exc:
            raise DownloadError(str(exc), 409) from None
        except OSError:
            raise DownloadError("系统文件不存在或无法读取，请重新保存", 404) from None
        return item, path

    def delete_after_push(self, download_id, *, dispatch_id):
        """Delete one successfully pushed local copy while retaining its audit row."""
        with self._cleanup_lock, FileLock(self._cleanup_path):
            item = self.repository.get(download_id)
            if item is None:
                return {"deleted": False, "already_deleted": False, "error": "下载记录不存在"}
            if item.get("file_deleted_at"):
                return {"deleted": False, "already_deleted": True, "error": None}
            try:
                path = self._path(item)
                path.unlink(missing_ok=True)
                with suppress(OSError):
                    path.parent.rmdir()
                deleted_at = self.now()
                item.update(
                    file_deleted_at=deleted_at,
                    cleanup_reason="pushed",
                    cleanup_dispatch_id=dispatch_id,
                    updated_at=deleted_at,
                )
                self.repository.save(item)
                return {"deleted": True, "already_deleted": False, "error": None}
            except Exception:
                logger.exception(
                    "successfully pushed cutting download cleanup failed",
                    extra={"download_id": download_id, "dispatch_id": dispatch_id},
                )
                return {
                    "deleted": False,
                    "already_deleted": False,
                    "error": "推送已成功，但系统保存文件删除失败",
                }

    def cleanup_expired(self, now=None):
        """Delete expired physical files while retaining their audit records."""
        retention_days = self.settings.file_download_retention_days
        result = {"cleaned": 0, "missing": 0, "failed": 0}
        if retention_days <= 0 or not self._cleanup_lock.acquire(blocking=False):
            return result
        process_lock = FileLock(self._cleanup_path)
        try:
            process_lock.acquire()
            reference = now or datetime.now(ZoneInfo(self.settings.timezone))
            cutoff = (reference - timedelta(days=retention_days)).isoformat(timespec="seconds")
            for item in self.repository.list_cleanup_candidates(cutoff):
                try:
                    path = self._path(item)
                    existed = path.is_file()
                    if existed:
                        path.unlink()
                    else:
                        result["missing"] += 1
                    with suppress(OSError):
                        path.parent.rmdir()
                    deleted_at = reference.isoformat(timespec="seconds")
                    item.update(
                        file_deleted_at=deleted_at,
                        cleanup_reason="retention_expired",
                        cleanup_retention_days=retention_days,
                        updated_at=deleted_at,
                    )
                    self.repository.save(item)
                    result["cleaned"] += 1
                except Exception:
                    result["failed"] += 1
                    logger.exception(
                        "expired cutting download cleanup failed",
                        extra={"download_id": item.get("download_id")},
                    )
            return result
        finally:
            process_lock.release()
            self._cleanup_lock.release()
