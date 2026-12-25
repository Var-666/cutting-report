from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.database.business_configuration import BusinessConfigurationRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.main import create_app
from app.models.database_sources import DatabaseSourceConfig
from app.modules.dispatch.magic_box import MagicBoxClient, MagicBoxError
from tests.site import PASSWORD, isolated_site

CONFIG = "/api/v1/database/configuration"
CUTTING = "/api/v1/cutting"
MACHINE = "192.0.2.10"


def test_dispatch_switches_live_and_rechecks_source_before_assignment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source = DatabaseSourceConfig(id="pdm", name="PDM", engine="sqlserver", host="pdm.invalid",
                                  port=1433, database="demo", username="reader", password="test", enabled=True)
    project = dict(project_id="P1", project_name="船体", ship_no="ship")
    plate = dict(**project, document_id="plate", document_no="A.GEN", version_id="v2", version=2,
                 catalog_id="D1", catalog_title="加工", file_path="P1/A.GEN", pbs_info=None, operator=None,
                 operator_job_no=None, operate_time=None, physical_version_no=None, physical_file_name=None,
                 physical_file_date=None, physical_file_operator=None, physical_file_operator_job_no=None,
                 physical_version_code=None)

    file_reads = []

    def query(_client, sql, parameters):
        if "SELECT DISTINCT" in sql:
            assert parameters == ("P1", "D1")
            return [{"file_format": ".gen"}]
        if "WITH page_documents" in sql:
            return [dict(plate, total_count=1)]
        if "FROM dbo.PDM_DesignDocumentInfo" in sql:
            if parameters == ("offline",):
                raise SqlServerConfigurationError("private")
            assert parameters == ("plate",)
            file_reads.append(parameters)
            return [plate.copy()]
        if "FROM dbo.PDM_NCDocumentCatalog" in sql:
            return [dict(catalog_id="D1", project_id="P1", title="加工")]
        assert "FROM dbo.BasicConfig_ProjectInfo" in sql
        return [project.copy()]

    def upload(**kwargs):
        assert kwargs["file_path"].read_bytes() == b"original"
        plate["version_id"] = "v3"
        return "remote-1"

    uploaded, assigned = Mock(side_effect=upload), Mock()
    monkeypatch.setattr(MagicBoxClient, "sync_time", Mock())
    monkeypatch.setattr(MagicBoxClient, "upload_task", uploaded)
    monkeypatch.setattr(MagicBoxClient, "assign_task", assigned)
    monkeypatch.setattr(SqlServerClient, "fetch_all", query)
    with isolated_site(tmp_path, pdm=source) as site:
        root = tmp_path / "source"
        (root / "P1").mkdir(parents=True)
        (root / "P1/A.GEN").write_bytes(b"original")
        site.account("admin", "admin")
        BusinessConfigurationRepository(site.db, deployment=site.deployment).update({
            "file_source_mode": "local", "file_source_local_root": str(root),
            "magic_box": dict(gateway="http://box.invalid", machine_ips=[MACHINE], token="test", secret="test"),
        }, updated_by="admin")
        with TestClient(create_app(site.deployment)) as client:
            client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD}).raise_for_status()
            observer = client.app.state.runtime.configuration_runtime
            clock = observer._clock()
            monkeypatch.setattr(observer, "_clock", lambda: clock)
            config = client.get(CONFIG).json()["data"]
            assert config["dispatch_catalog_mode"] == "postgres"
            assert not client.get(f"{CUTTING}/status").json()["data"]["pdm"]["enabled"]
            invalid = dict(config, dispatch_catalog_mode="sqlserver", file_database_enabled=False)
            assert client.put(CONFIG, json=invalid).status_code == 422

            published = PostgresPdmCatalogRepository(site.settings, site.db)

            def switch(mode: str):
                nonlocal clock
                saved = client.put(CONFIG, json=dict(config, dispatch_catalog_mode=mode))
                assert saved.is_success, saved.text
                clock += 6
                observer.poll()
                status = client.get(f"{CUTTING}/status").json()["data"]
                assert status["pdm"]["mode"] == mode
                assert status["can_push"] == (mode == "sqlserver" or published.has_snapshot())

            switch("sqlserver")
            assert client.get(f"{CUTTING}/projects").json()["data"]["items"][0]["project_id"] == "P1"
            assert client.get(f"{CUTTING}/catalogs?project_id=P1").json()["data"]["tree"][0]["title"] == "加工"
            files = client.get(f"{CUTTING}/files?project_id=P1&catalog_id=D1").json()["data"]
            assert files["file_formats"] == [".gen"]
            assert files["items"][0]["path_available"]
            orders = f"{CUTTING}/dispatches"
            request = dict(document_id="plate", document_no=files["items"][0]["document_no"],
                           version_id="v2", file_path="P1/A.GEN", machine_ip=MACHINE)
            # A rename between selection and submission must not create a dispatch.
            plate["document_no"] = "B.GEN"
            renamed = client.post(orders, json=request)
            assert renamed.status_code == 422 and "文件名" in renamed.json()["detail"]
            stale = {key: value for key, value in request.items() if key != "machine_ip"}
            batch = client.post(f"{orders}/batch", json={"machine_ip": MACHINE, "items": [stale]})
            rejected = batch.json()["data"]["items"][0]
            assert rejected["status"] == "failed" and rejected["dispatch"] is None
            assert "文件名" in rejected["error"]
            plate["document_no"] = "A.GEN"
            for field in ("document_no", "version_id"):
                value = plate[field]
                plate[field] = None
                page = client.get(f"{CUTTING}/files?project_id=P1").json()["data"]
                assert not page["items"][0]["path_available"]
                assert client.post(orders, json=request).status_code == 422
                plate[field] = value

            wrong = client.post(orders, json=dict(request, machine_ip="192.0.2.11")).json()["data"]
            assert client.post(f"{orders}/{wrong['dispatch_id']}/execute").status_code == 409
            uploaded.assert_not_called()
            batch_item = {k: v for k, v in request.items() if k != "machine_ip"}
            result = client.post(f"{orders}/batch", json={
                "machine_ip": MACHINE, "items": [batch_item, dict(batch_item, document_id="offline")],
            })
            assert result.status_code == 201 and "private" not in result.text, result.text
            created, failed = result.json()["data"]["items"]
            assert (created["status"], failed["status"]) == ("created", "failed")
            assert created["dispatch"]["source_mode"] == "local"
            order = f"{orders}/{created['dispatch']['dispatch_id']}"
            # Upload succeeds but a version change prevents assignment.
            response = client.post(f"{order}/execute")
            assert response.status_code == 409, response.text
            assigned.assert_not_called()
            assert client.get(order).json()["data"]["stage"] == "assign_failed"
            file_reads.clear()
            assert client.post(f"{order}/execute").status_code == 409
            assert file_reads == [("plate",)]
            uploaded.assert_called_once()
            assigned.assert_not_called()
            plate["version_id"] = "v2"
            published.publish("local", 1, "a" * 64, [dict(project, project_name="本地清单")],
                              [dict(project_id="P1", catalog_id="D1", title="加工")],
                              [dict(document_id="plate", document_no="A.GEN", project_id="P1", catalog_id="D1",
                                    version_id="v2", file_path="P1/A.GEN")])
            with monkeypatch.context() as offline:
                offline.setattr(SqlServerClient, "fetch_all", Mock(side_effect=SqlServerConfigurationError("private")))
                failure = client.get(f"{CUTTING}/files?project_id=P1")
                assert failure.status_code == 503 and "private" not in failure.text
                switch("postgres")
                local = client.get(f"{CUTTING}/projects").json()["data"]["items"][0]
                assert local["project_name"] == "本地清单"
                assert client.post(orders, json=request).status_code == 409
                assert client.get(order).json()["data"]["can_execute"]
                sent = client.post(f"{order}/execute").json()["data"]
                assert sent["status"] == "sent" and sent["remote_task_id"] == "remote-1"
                uploaded.assert_called_once()
                assigned.assert_called_once()

            # Retry an explicit upload rejection after switching in either direction.
            for previous, target in [("postgres", "sqlserver"), ("sqlserver", "postgres")]:
                uploaded.reset_mock()
                assigned.reset_mock()
                uploaded.side_effect = [MagicBoxError("上传被拒绝"), "remote-2"]
                order = client.post(orders, json=request).json()["data"]
                execute = f"{orders}/{order['dispatch_id']}/execute"
                assert client.post(execute).status_code == 502
                failed = client.get(f"{orders}/{order['dispatch_id']}").json()["data"]
                assert failed["stage"] == "upload_failed" and failed["can_execute"], previous
                switch(target)
                response = client.post(execute)
                assert response.status_code == 200, response.text
                sent = response.json()["data"]
                assert sent["status"] == "sent" and sent["source_mode"] == "local"
                assert sent["download_id"] == failed["download_id"]
                assert uploaded.call_count == 2 and assigned.call_count == 1

            # Selection, download and retry may each happen after a switch.
            switch("sqlserver")
            order = client.post(orders, json=request).json()["data"]
            switch("postgres")
            uploaded.side_effect = [MagicBoxError("上传被拒绝"), "remote-3"]
            execute = f"{orders}/{order['dispatch_id']}/execute"
            assert client.post(execute).status_code == 502
            switch("sqlserver")
            response = client.post(execute)
            assert response.status_code == 200, response.text

            # A real change to the file still blocks execution across a mode switch.
            uploaded.reset_mock()
            assigned.reset_mock()
            switch("postgres")
            order = client.post(orders, json=request).json()["data"]
            switch("sqlserver")
            plate["document_no"] = "B.GEN"
            assert client.post(f"{orders}/{order['dispatch_id']}/execute").status_code == 409
            uploaded.assert_not_called()
            assigned.assert_not_called()

            # A recognized prefix only suggests a segment. Persist edits before downloading.
            plate["document_no"] = "SABC123-old.gen"
            uploaded.side_effect = None
            uploaded.return_value = "remote-edited"
            for segment, prefix in [("410S", "ship_410S_V2"), (None, "ship_V2")]:
                data = dict(batch_item, document_no=plate["document_no"], segment_name=segment,
                            material="B", thickness=12, quantity=3)
                response = client.post(f"{orders}/batch", json={"machine_ip": MACHINE, "items": [data]})
                created = response.json()["data"]["items"][0]["dispatch"]
                assert created["segment_name"] == segment
                execute = f"{orders}/{created['dispatch_id']}/execute"
                uploaded.reset_mock()
                assigned.reset_mock()
                assigned.side_effect = [MagicBoxError("指派失败"), None]
                assert client.post(execute).status_code == 502
                file_reads.clear()
                result = client.post(execute)
                assert result.status_code == 200, result.text
                assert file_reads == [("plate",)]
                assert result.json()["data"]["segment_name"] == segment
                uploaded.assert_called_once()
                params = uploaded.call_args.kwargs
                assert params["task_name"] == f"{prefix}_SABC123-old.gen"
                assert (params["material"], params["thickness"], params["count"]) == ("B", 12, 3)
                assert assigned.call_args.kwargs == dict(task_identifier=created["task_identifier"], machine_ip=MACHINE)
                assert assigned.call_args_list[0] == assigned.call_args_list[1]
