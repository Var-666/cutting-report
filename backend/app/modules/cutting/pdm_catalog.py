# pyright: strict

from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID

from pydantic import BaseModel, ValidationError

from app.database.pdm_catalog import CatalogFileCreation, CatalogFileReplacement, PostgresPdmCatalogRepository
from app.database.source_registry import DatabaseSourceRegistry
from app.database.sqlserver import SqlServerClient, SqlServerConfigurationError
from app.modules.cutting.pdm_catalog_contracts import (
    PdmCatalogDirectory, PdmCatalogFile, PdmCatalogFileCreate, PdmCatalogFileVersion,
    PdmCatalogFilesReceipt, PdmCatalogFilesRequest, PdmCatalogProject,
    PdmCatalogSnapshotReceipt, PdmCatalogSnapshotRequest,
)
from app.modules.pdm.repository import SqlServerPdmRepository


class PdmCatalogValidationError(ValueError):
    pass


_DOCUMENT_DETAILS = {'pbs_info', 'operator', 'operator_job_no', 'operate_time'}


def _payload_hash(payload: dict[str, object]) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return sha256(serialized.encode()).hexdigest()


def publish_catalog_snapshot(
    repository: PostgresPdmCatalogRepository, snapshot: PdmCatalogSnapshotRequest, *, initial_only: bool = False,
) -> PdmCatalogSnapshotReceipt:
    projects: list[dict[str, object]] = []
    directories: list[dict[str, object]] = []
    files: list[dict[str, object]] = []
    project_ids: set[str] = set()
    document_ids: set[str] = set()
    for index, project in enumerate(snapshot.projects):
        prefix = f'projects[{index}]'
        if project.project_id in project_ids:
            raise PdmCatalogValidationError(f'{prefix}.project_id: duplicate project ID')
        project_ids.add(project.project_id)
        projects.append(project.model_dump(mode='json', exclude={'catalogs', 'files'}))

        catalog_ids = {directory.catalog_id for directory in project.catalogs}
        children: dict[str | None, list[str]] = defaultdict(list)
        seen: set[str] = set()
        for i, directory in enumerate(project.catalogs):
            if directory.catalog_id in seen:
                raise PdmCatalogValidationError(f'{prefix}.catalogs[{i}].catalog_id: duplicate catalog ID')
            seen.add(directory.catalog_id)
            if directory.parent_id is not None and directory.parent_id not in catalog_ids:
                raise PdmCatalogValidationError(f'{prefix}.catalogs[{i}].parent_id: parent catalog not found in project')
            children[directory.parent_id].append(directory.catalog_id)
            directories.append({'project_id': project.project_id, **directory.model_dump(mode='json')})

        pending = children[None].copy()
        visited = 0
        while pending:
            visited += 1
            pending.extend(children[pending.pop()])
        if visited != len(catalog_ids):
            raise PdmCatalogValidationError(f'{prefix}.catalogs: parent cycle')

        for i, file in enumerate(project.files):
            if file.document_id in document_ids:
                raise PdmCatalogValidationError(f'{prefix}.files[{i}].document_id: duplicate document ID')
            document_ids.add(file.document_id)
            if file.catalog_id not in catalog_ids:
                raise PdmCatalogValidationError(f'{prefix}.files[{i}].catalog_id: catalog not found in project')
            files.append({'project_id': project.project_id, **file.model_dump(mode='json')})

    repository.publish(snapshot.snapshot_id, snapshot.revision, _payload_hash(snapshot.model_dump(mode='json')),
                       projects, directories, files,
                       initial_only=initial_only)
    return PdmCatalogSnapshotReceipt(snapshot_id=snapshot.snapshot_id, revision=snapshot.revision)


def import_initial_catalog(
    repository: PostgresPdmCatalogRepository, source: SqlServerPdmRepository,
) -> PdmCatalogSnapshotReceipt:
    projects, directories, files = source.initial_catalog_rows()
    if not projects:
        raise PdmCatalogValidationError('PDM 源库没有可导入的项目')
    project_rows: dict[str, PdmCatalogProject] = {}
    for row in projects:
        project = PdmCatalogProject.model_validate({
            **_model_fields(row, PdmCatalogProject),
            'catalogs': [],
            'files': [],
        })
        if project.project_id in project_rows:
            raise PdmCatalogValidationError('PDM 源库存在重复项目')
        project_rows[project.project_id] = project
    for row in directories:
        project = project_rows.get(str(row['project_id']))
        if project is None:
            raise PdmCatalogValidationError('PDM 源库目录的项目在导入期间发生变化')
        project.catalogs.append(PdmCatalogDirectory.model_validate(_model_fields(row, PdmCatalogDirectory)))
    for row in files:
        project = project_rows.get(str(row['project_id']))
        if project is None:
            raise PdmCatalogValidationError('PDM 源库文档的项目在导入期间发生变化')
        project.files.append(PdmCatalogFile.model_validate(_model_fields(row, PdmCatalogFile)))
    return publish_catalog_snapshot(repository, PdmCatalogSnapshotRequest(
        snapshot_id='pdm-initial-import', revision=1, projects=list(project_rows.values()),
    ), initial_only=True)


def _model_fields(row: dict[str, object], model: type[BaseModel]) -> dict[str, object]:
    values: dict[str, object] = {}
    for key in model.model_fields.keys() & row.keys():
        value = row[key]
        if isinstance(value, date):
            value = value.isoformat()
        elif value is not None and (
            key.endswith('_id') or key in {'version', 'physical_page_size'} or isinstance(value, UUID)
            or (isinstance(value, Decimal) and key != 'sort_sn')
        ):
            value = str(value)
        if isinstance(value, str) and key == 'ship_no' and not value.strip():
            value = None
        values[key] = value
    return values


def _read_new_projects(
    repository: PostgresPdmCatalogRepository, sources: DatabaseSourceRegistry, project_ids: list[str],
) -> list[dict[str, object]]:
    missing = repository.projects_to_import(project_ids)
    if not missing:
        return []
    settings = repository.settings
    if not settings.file_database_enabled:
        raise SqlServerConfigurationError('PDM 数据源未启用')
    client = sources.client(settings.file_source_key)
    if not isinstance(client, SqlServerClient):
        raise SqlServerConfigurationError('PDM 数据源必须使用 SQL Server')
    source = SqlServerPdmRepository(settings, client=client)
    projects: list[dict[str, object]] = []
    for row in source.projects_by_id(missing):
        try:
            project = PdmCatalogProject.model_validate({
                **_model_fields(row, PdmCatalogProject), 'catalogs': [], 'files': [],
            })
        except ValidationError as error:
            raise SqlServerConfigurationError('PDM 返还的项目资料不完整') from error
        projects.append(project.model_dump(mode='json', exclude={'catalogs', 'files'}))
    return projects


def update_catalog_files(
    repository: PostgresPdmCatalogRepository, update: PdmCatalogFilesRequest, sources: DatabaseSourceRegistry,
) -> PdmCatalogFilesReceipt:
    document_ids: set[str] = set()
    creations: list[CatalogFileCreation] = []
    replacements: list[CatalogFileReplacement] = []
    for index, item in enumerate(update.files):
        if item.document_id in document_ids:
            raise PdmCatalogValidationError(f'files[{index}].document_id: duplicate document ID')
        document_ids.add(item.document_id)
        # Clear metadata belonging to the former physical version when replacing it.
        payload = PdmCatalogFileVersion(version_id=item.new_version_id, version=item.version,
                                        file_path=item.file_path).model_dump(mode='json')
        payload.update(item.model_dump(
            mode='json', include=_DOCUMENT_DETAILS, exclude_unset=True,
        ))
        if isinstance(item, PdmCatalogFileCreate):
            creations.append(CatalogFileCreation(item.project_id, item.document_id, item.document_no,
                                                 item.catalog_path.split('/'), payload))
        else:
            replacements.append(CatalogFileReplacement(item.project_id, item.document_id, item.old_version_id, payload))

    fingerprint = _payload_hash({
        'request_id': update.request_id,
        'files': [item.model_dump(mode='json', exclude=_DOCUMENT_DETAILS - item.model_fields_set)
                  for item in update.files],
    })
    projects = _read_new_projects(repository, sources, sorted({item.project_id for item in creations}))
    repository.apply_file_changes(update.request_id, fingerprint, creations, replacements, projects)
    return PdmCatalogFilesReceipt(request_id=update.request_id, created_count=len(creations),
                                  updated_count=len(replacements))
