from tests.web_fixtures import embedded_app, replace_database_services
from dataclasses import replace
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from urllib.parse import parse_qs, urlsplit
from fastapi.testclient import TestClient
import pytest
from app.api.auth import optional_user
from app.api.downloads import router
from app.services.file_download_service import DownloadError
from app.services.file_source import HttpFileSource, FileSourceError
from app.workers.download_cleanup_worker import DownloadCleanupWorker


from tests.file_download_fixtures import ADMIN
from tests.file_download_fixtures import make_service
from tests.file_download_fixtures import settings


def test_expired_download_file_is_deleted_but_audit_record_is_retained(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    result = service.download(**payload, user=ADMIN)
    item, path = service.local_file(result["download_id"])
    completed_at = datetime.fromisoformat(item["downloaded_at"])
    old = (completed_at - timedelta(days=8)).isoformat(timespec="seconds")
    item.update(downloaded_at=old, updated_at=old)
    service.repository.save(item)

    cleanup = service.cleanup_expired(now=completed_at)

    assert cleanup == {"cleaned": 1, "missing": 0, "failed": 0}
    assert not path.exists()
    stored = service.repository.get(result["download_id"])
    assert stored["status"] == "downloaded"
    assert stored["cleanup_reason"] == "retention_expired"
    public = service.list()["items"][0]
    assert public["status_label"] == "已自动清理"
    assert public["available"] is False
    with pytest.raises(DownloadError, match="保留期"):
        service.local_file(result["download_id"])
    assert service.cleanup_expired(now=completed_at) == {"cleaned": 0, "missing": 0, "failed": 0}


def test_recent_download_is_not_cleaned(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    result = service.download(**payload, user=ADMIN)
    item, path = service.local_file(result["download_id"])
    completed_at = datetime.fromisoformat(item["downloaded_at"])

    assert service.cleanup_expired(now=completed_at + timedelta(days=6, hours=23)) == {
        "cleaned": 0,
        "missing": 0,
        "failed": 0,
    }
    assert path.is_file()


def test_cleanup_never_follows_a_symlink_outside_download_root(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    result = service.download(**payload, user=ADMIN)
    item, path = service.local_file(result["download_id"])
    completed_at = datetime.fromisoformat(item["downloaded_at"])
    old = (completed_at - timedelta(days=8)).isoformat(timespec="seconds")
    item.update(downloaded_at=old, updated_at=old)
    service.repository.save(item)
    external = tmp_path / "must-stay.gen"
    external.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(external)

    assert service.cleanup_expired(now=completed_at) == {
        "cleaned": 0,
        "missing": 0,
        "failed": 1,
    }
    assert external.read_bytes() == b"GEN DATA\n"
    assert not service.repository.get(result["download_id"]).get("file_deleted_at")


def test_cleanup_worker_runs_immediately_and_stops_cleanly():
    completed = threading.Event()

    class Service:
        calls = 0

        def cleanup_expired(self):
            self.calls += 1
            completed.set()
            return {"cleaned": 0, "missing": 0, "failed": 0}

    service = Service()
    worker = DownloadCleanupWorker(
        replace(settings, file_download_retention_days=7),
        service,
    )
    worker.start()
    assert completed.wait(1)
    worker.stop()
    assert service.calls == 1
    assert not worker.thread.is_alive()


def test_symlink_cannot_escape_download_root(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    result = service.download(**payload, user=ADMIN)
    _, path = service.local_file(result["download_id"])
    external = tmp_path / "external.gen"
    external.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(external)
    with pytest.raises(DownloadError, match="路径校验失败"):
        service.local_file(result["download_id"])


def test_restart_marks_only_incomplete_records_failed(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    finished = service.download(**payload, user=ADMIN)
    pending = dict(finished, download_id="dl_" + "a" * 32, status="downloading")
    service.repository.save(pending)
    service.repository.recover_interrupted(service.now())
    assert service.repository.get(pending["download_id"])["status"] == "failed"
    assert service.repository.get(finished["download_id"])["status"] == "downloaded"


@pytest.mark.parametrize("user,expected", [(None, 401), ({"role": "worker"}, 403)])
def test_download_routes_are_admin_only(tmp_path, state_database, user, expected):
    service, payload = make_service(tmp_path, state_database)
    app = embedded_app()
    app.include_router(router)
    replace_database_services(app, file_downloads=service)
    app.dependency_overrides[optional_user] = lambda: user
    client = TestClient(app)
    assert client.post("/api/v1/cutting/downloads", json=payload).status_code == expected
    assert client.get("/api/v1/cutting/downloads").status_code == expected
    assert service.repository.list(1, 10)[1] == 0


def test_api_download_saves_record_without_exposing_file_content(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    app = embedded_app()
    app.include_router(router)
    replace_database_services(app, file_downloads=service)
    app.dependency_overrides[optional_user] = lambda: ADMIN

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "test-request"
        return await call_next(request)

    client = TestClient(app)
    response = client.post("/api/v1/cutting/downloads", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    listing = client.get("/api/v1/cutting/downloads").json()
    assert "GEN DATA" not in str(listing)
    assert client.get(f"/api/v1/cutting/downloads/{data['download_id']}/file").status_code == 404
    assert client.get(f"/api/v1/cutting/downloads/{data['download_id']}/preview").status_code == 404
    assert client.post("/api/v1/cutting/downloads", json={**payload, "url": "http://untrusted/"}).status_code == 422


def test_real_http_transport_get_and_redirect_not_followed(tmp_path, state_database):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            parameters = parse_qs(urlsplit(self.path).query)
            if parameters.get("filepath") == [r"Root\redirect.gen"]:
                self.send_response(302)
                self.send_header("Location", "/must-not-follow")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"GEN DATA\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = replace(settings, file_http_base_url=f"http://127.0.0.1:{server.server_port}", file_http_authorization="", file_http_cookie="")
        source = HttpFileSource(cfg)
        target = tmp_path / "actual.gen"
        source.download(r"Root\中文.gen", target)
        assert target.read_bytes() == b"GEN DATA\n"
        with pytest.raises(FileSourceError, match="302"):
            source.download(r"Root\redirect.gen", tmp_path / "redirect.gen")
        assert len(requests) == 2
        assert all(urlsplit(path).path == "/FOWebApi/api/FO/FilePreView" for path in requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_concurrency_limit_does_not_create_or_fetch_file(tmp_path, state_database):
    service, payload = make_service(tmp_path, state_database)
    service._slots.acquire()
    service._slots.acquire()
    try:
        with pytest.raises(DownloadError) as error:
            service.download(**payload, user=ADMIN)
        assert error.value.status_code == 429
        assert not service.source.opener.requests
        assert service.list()["total"] == 0
    finally:
        service._slots.release()
        service._slots.release()
