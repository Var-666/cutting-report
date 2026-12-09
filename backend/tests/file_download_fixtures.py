from dataclasses import replace
from io import BytesIO
from app.config import Settings
from app.database.downloads import DownloadRepository
from app.modules.pdm.repository import MockPdmRepository
from app.services.file_download_service import FileDownloadService
from app.services.file_source import HttpFileSource


settings = Settings()


ADMIN = {"user_id": "test-admin", "display_name": "管理员", "role": "admin"}


class Response(BytesIO):
    def __init__(self, content=b"GEN DATA\n", headers=None, status=200):
        super().__init__(content)
        self.headers = headers if headers is not None else {"Content-Type": "application/octet-stream", "Content-Length": str(len(content))}
        self.status = status


class Opener:
    def __init__(self, content=b"GEN DATA\n", headers=None, status=200, error=None):
        self.content, self.headers, self.status, self.error = content, headers, status, error
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:
            raise self.error
        return Response(self.content, self.headers, self.status)


def make_service(tmp_path, state_database, source=None):
    cfg = replace(settings, project_root=tmp_path, file_download_max_bytes=1024, file_http_authorization="", file_http_cookie="",
                  file_http_base_url="http://files.internal:8800")
    repository = DownloadRepository(state_database)
    pdm = MockPdmRepository()
    pdm.mode = "sqlserver"
    source = source or HttpFileSource(cfg, opener=Opener())
    service = FileDownloadService(cfg, repository, pdm, source)
    raw = pdm.get_file("F1A0796D-7118-4E37-8F69-B6D917BD6456")
    payload = {"document_id": raw["document_id"], "version_id": raw["version_id"], "file_path": raw["file_path"]}
    return service, payload
