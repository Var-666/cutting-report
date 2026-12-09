from pathlib import Path

import pytest

from app.modules.pdm.repository import MockPdmRepository
from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.modules.cutting.dispatch_repository import DispatchRepository
from app.services.file_source import LocalFileSource
from tests.dispatch_fixtures import dispatch_service as _service


def test_dispatch_history_saves_ship_and_segment_without_reading_pdm_when_listing(state_database, tmp_path):
    service, repository, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    source['document_no'] = 'S802C120A001.gen'
    draft = service.create_dispatch(document_id=source['document_id'], machine_ip='10.1.133.197',
                                    material='A0', thickness=12, quantity=3, user=admin)
    assert (draft['ship_no'], draft['segment_name']) == ('CMYZ0177', '802C')
    expected_location = '扬州切割联调项目 / 船体专业 / PK-707C1 / GEN切割文件'
    assert draft['file_location'] == expected_location
    service.pdm.get_file = lambda *_: (_ for _ in ()).throw(AssertionError('history must stay local'))
    service.pdm.list_catalogs = lambda *_: (_ for _ in ()).throw(AssertionError('history must stay local'))
    service.pdm.projects[0]['ship_no'] = 'CHANGED'
    item = service.list_dispatches(page=1, page_size=10)['items'][0]
    assert item['dispatch_id'] == draft['dispatch_id']
    assert (item['ship_no'], item['segment_name'], item['quantity']) == ('CMYZ0177', '802C', 3)
    assert item['file_location'] == expected_location


def test_dispatch_history_reads_nullable_ship_and_segment_from_imported_records(state_database, tmp_path):
    service, repository, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    source['document_no'] = 'S802C120A001.gen'
    draft = service.create_dispatch(document_id=source['document_id'], machine_ip='10.1.133.197',
                                    material='A0', thickness=12, quantity=1, user=admin)
    with repository.connect() as connection:
        connection.execute('UPDATE cutting_dispatches SET ship_no=NULL, segment_name=NULL, file_location=NULL')
    repository.initialize()
    repository.initialize()
    saved = repository.get(draft['dispatch_id'])
    assert saved['ship_no'] is None and saved['segment_name'] is None
    assert saved['task_identifier'] == draft['task_identifier']
    history = service.list_dispatches(page=1, page_size=10)['items'][0]
    assert history['ship_no'] is None
    assert history['segment_name'] == '802C'
    assert history['file_location'] is None


def test_dispatch_location_keeps_repeated_directory_titles_and_one_project_root(state_database, tmp_path):
    service, repository, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    project_id = source['project_id']
    service.pdm.projects[0]['project_name'] = '18600-2'
    titles = ['18600-2', '船体', '船体', '410S', '板材', 'Gen指令']
    service.pdm.catalogs = [dict(catalog_id=f'path-{index}', project_id=project_id,
        parent_id=f'path-{index-1}' if index else None, title=title)
        for index, title in enumerate(titles)]
    source.update(catalog_id='path-5', catalog_title='Gen指令')
    draft = service.create_dispatch(document_id=source['document_id'], machine_ip='10.1.133.197',
                                    material='A0', thickness=12, quantity=1, user=admin)
    expected = '18600-2 / 船体 / 船体 / 410S / 板材 / Gen指令'
    assert draft['file_location'] == expected
    assert repository.get(draft['dispatch_id'])['file_location'] == expected


def test_local_file_source_stays_inside_read_only_root(tmp_path: Path) -> None:
    root = tmp_path / "files"
    source = root / "CMYZ0177" / "sample.GEN"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"GEN DATA")
    target = tmp_path / "download" / "sample.GEN"
    file_source = LocalFileSource(root)

    assert file_source.exists(r"CMYZ0177\sample.GEN") is True
    assert file_source.download(r"CMYZ0177\sample.GEN", target) == target
    assert target.read_bytes() == b"GEN DATA"
    with pytest.raises(ValueError):
        file_source.resolve("../outside.GEN")


def test_mock_pdm_supports_project_catalog_file_and_status_queries(state_database, tmp_path: Path) -> None:
    service, _dispatches, _admin = _service(state_database, tmp_path)
    project = service.list_projects("0177", 10)[0]
    catalogs = service.list_catalogs(project["project_id"])
    files = service.list_files(
        project["project_id"],
        catalog_id="CAT-GEN",
        status="pending",
        keyword="f7e50",
        page=1,
        page_size=10,
    )

    assert catalogs["items"][-1]["level"] == 2
    assert files["total"] == 1
    assert files["items"][0]["path_available"] is True
    assert files["items"][0]["status_label"] == "待派发"


@pytest.mark.parametrize("published", [False, True])
def test_directory_format_filter_applies_before_pagination(state_database, tmp_path: Path, published: bool) -> None:
    service, _, _ = _service(state_database, tmp_path)
    source = MockPdmRepository()
    first, second, other_directory = source.files
    first.update(document_no="tank-1", file_path="folder.with.dot/tank-1.NC")
    second["document_no"] = "tank-2.GEN"
    other_directory["document_no"] = "tank-3.txt"
    source.files.append({**second, "document_id": "other-tank", "document_no": "tank-4.gen"})
    if published:
        repository = PostgresPdmCatalogRepository(service.settings, state_database)
        repository.publish("format-test", 1, "format-test", source.projects, source.catalogs, source.files)
        service.pdm = repository
    else:
        service.pdm = source

    filters = dict(catalog_id=first["catalog_id"], status="all", keyword="tank", page_size=1)
    unfiltered = service.list_files(first["project_id"], page=1, **filters)
    assert unfiltered["file_formats"] == [".gen", ".nc"]
    nc_files = service.list_files(first["project_id"], file_format=".nc", page=1, **filters)
    assert nc_files["total"] == 1
    assert nc_files["items"][0]["document_no"] == "tank-1"
    assert nc_files["items"][0]["file_format"] == ".nc"
    for page, filename in [(1, "tank-2.GEN"), (2, "tank-4.gen")]:
        filtered = service.list_files(first["project_id"], file_format=".GEN", page=page, **filters)
        assert filtered["total"] == 2
        assert [file["document_no"] for file in filtered["items"]] == [filename]
    assert service.list_files(first["project_id"], file_format=".txt", page=1, **filters)["total"] == 0


def test_file_list_keeps_selected_path_available_with_physical_history(state_database, tmp_path: Path) -> None:
    service, _dispatches, _admin = _service(state_database, tmp_path)
    service.pdm.files[0]["physical_file_count"] = 3

    files = service.list_files(
        service.pdm.projects[0]["project_id"],
        catalog_id="CAT-GEN",
        status="pending",
        keyword="f7e50",
        page=1,
        page_size=10,
    )

    assert files["items"][0]["path_available"] is True
    assert files["items"][0]["normalized_path"].endswith("f7e50f62-d508-430e-8309-8bf309568095.GEN")


@pytest.mark.parametrize(
    ("status", "stage", "label"),
    [("sent", "complete", "已派发"), ("push_failed", "assign_failed", "推送失败"),
     ("pushing", "assigning", "正在推送")],
)
def test_file_list_dispatch_status_matches_local_record(state_database, tmp_path: Path, status: str, stage: str, label: str) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    task = service.create_dispatch(
        document_id=source["document_id"], machine_ip="10.1.133.196",
        material="AH36", thickness=12, quantity=1, user=admin,
    )
    dispatches.transition(task["dispatch_id"], expected={task["status"]}, status=status,
                          stage=stage, now="2026-10-21T10:00:00+08:00")
    result = service.list_files(source["project_id"], catalog_id=None, status="all",
                                keyword="", page=1, page_size=20)
    item = next(item for item in result["items"] if item["document_id"] == source["document_id"])
    assert item["dispatch_status"] == {
        "status": status, "status_label": label,
        "stage_label": service.get_dispatch(task["dispatch_id"])["stage_label"],
    }
    assert source["custom6"] == "", "listing status must not write to PDM"
    assert item["status_label"] == "待派发", "keep the existing PDM status contract"


def test_file_list_uses_latest_matching_version_outside_history_page(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    task = service.create_dispatch(
        document_id=source["document_id"], machine_ip="10.1.133.196",
        material="AH36", thickness=12, quantity=1, user=admin,
    )
    dispatches.create({**task, "status": "sent", "stage": "complete"}, user=admin, now="2090-01-01")
    for index in range(12):
        dispatches.create({**task, "document_id": f"other-{index}"}, user=admin, now="2091-01-01")
    assert all(item["document_id"] != source["document_id"] for item in dispatches.list(page=1, page_size=10)[0])

    def listed():
        return service.list_files(source["project_id"], catalog_id=None, status="all", keyword="",
                                  page=1, page_size=20)["items"]

    rows = listed()
    assert next(item for item in rows if item["document_id"] == source["document_id"])["dispatch_status"]["status"] == "sent"
    assert all(item["dispatch_status"] is None for item in rows if item["document_id"] != source["document_id"])
    source["version_id"] = "NEW-VERSION"
    assert next(item for item in listed() if item["document_id"] == source["document_id"])["dispatch_status"] is None
    assert dispatches.latest_for_files([]) == {}


def test_dispatch_summary_backfills_existing_history_and_survives_restart(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    task = service.create_dispatch(
        document_id=source["document_id"], machine_ip="10.1.133.196",
        material="AH36", thickness=12, quantity=1, user=admin,
    )
    sent = dispatches.create({**task, "status": "sent", "stage": "complete"},
                             user=admin, now="2090-01-01")
    key = (source["document_id"], source["version_id"])
    with dispatches.connect() as connection:
        connection.execute("DELETE FROM cutting_file_dispatch_status")
    dispatches.initialize()
    summary = dispatches.latest_for_files([key])[key]
    assert summary["dispatch_id"] == sent["dispatch_id"]
    assert summary["status"] == "sent"
    assert summary["machine_ip"] == sent["machine_ip"]
    assert summary["updated_at"] == sent["updated_at"]
    with dispatches.connect() as connection:
        connection.execute("DELETE FROM cutting_dispatches WHERE dispatch_id = %s", (sent["dispatch_id"],))
    dispatches.initialize()
    assert dispatches.latest_for_files([key])[key] == summary, "older surviving history must not replace the summary"
    with dispatches.connect() as connection:
        connection.execute("DELETE FROM cutting_dispatches")
    restarted = DispatchRepository(dispatches.database)
    restarted.initialize()
    restarted.recover_interrupted("2091-01-01")
    assert restarted.latest_for_files([key])[key] == summary
    assert restarted.list(page=1, page_size=10)[1] == 0


def test_dispatch_summary_ignores_older_task_updates_and_keeps_versions_separate(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    older = service.create_dispatch(
        document_id=source["document_id"], machine_ip="10.1.133.196",
        material="AH36", thickness=12, quantity=1, user=admin,
    )
    newer = dispatches.create({**older, "status": "pushing", "stage": "uploaded",
                               "machine_ip": "10.1.133.197"}, user=admin, now="2090-01-01")
    dispatches.transition(older["dispatch_id"], expected={older["status"]}, status="sent",
                          stage="complete", now="2092-01-01")
    key = (source["document_id"], source["version_id"])
    assert dispatches.latest_for_files([key])[key]["dispatch_id"] == newer["dispatch_id"]
    dispatches.recover_interrupted("2093-01-01")
    summary = dispatches.latest_for_files([key])[key]
    assert summary["dispatch_id"] == newer["dispatch_id"]
    assert summary["status"] == "push_failed"
    assert summary["stage"] == "upload_unknown"
    for version in (None, "v2"):
        dispatches.create({**older, "version_id": version, "status": "sent", "stage": "complete"},
                           user=admin, now="2094-01-01")
    summaries = dispatches.latest_for_files([key, (key[0], ""), (key[0], "v2")])
    assert len(summaries) == 3
    assert summaries[key] == summary
    assert summaries[(key[0], "")]["status"] == "sent"


def test_dispatch_summary_rolls_back_with_history_changes(state_database, tmp_path: Path) -> None:
    service, dispatches, admin = _service(state_database, tmp_path)
    source = service.pdm.files[0]
    task = service.create_dispatch(
        document_id=source["document_id"], machine_ip="10.1.133.196",
        material="AH36", thickness=12, quantity=1, user=admin,
    )
    key = (source["document_id"], source["version_id"])
    summary = dispatches.latest_for_files([key])[key]
    with pytest.raises(RuntimeError, match="rollback"):
        with dispatches.database.connect() as connection:
            bound = DispatchRepository(dispatches.database, connection=connection)
            bound.transition(task["dispatch_id"], expected={task["status"]}, status="sent",
                             stage="complete", now="2090-01-01")
            bound.create({**task, "document_id": "rolled-back"}, user=admin, now="2091-01-01")
            raise RuntimeError("rollback")
    assert dispatches.latest_for_files([key])[key] == summary
    assert dispatches.latest_for_files([("rolled-back", key[1])]) == {}
    assert dispatches.get(task["dispatch_id"])["status"] == task["status"]


def test_download_status_does_not_query_magic_box_configuration(state_database, tmp_path: Path) -> None:
    service, _dispatches, _admin = _service(state_database, tmp_path)

    class UnexpectedMagicConfig:
        def public_status(self):
            raise AssertionError("download status must not query production SYS_CONFIG")

    service.magic_config = UnexpectedMagicConfig()
    result = service.status(include_magic=False)

    assert result["magic_box"]["configured"] is False
    assert result["can_push"] is False
    assert result["can_query"] is True
