# pyright: strict

from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID

from pydantic import BaseModel

from app.database.pdm_catalog import CatalogFileCreation, CatalogFileReplacement, PostgresPdmCatalogRepository
from app.modules.cutting.pdm_catalog_contracts import (
    PdmCatalogDirectory, PdmCatalogFileCreate, PdmCatalogFileVersion,
    PdmCatalogFilesReceipt, PdmCatalogFilesRequest, PdmCatalogProject, PdmImportedCatalogFile,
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
    configuration_revision: int | None = None,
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
                       initial_only=initial_only, configuration_revision=configuration_revision)
    return PdmCatalogSnapshotReceipt(snapshot_id=snapshot.snapshot_id, revision=snapshot.revision)


def import_initial_catalog(
    repository: PostgresPdmCatalogRepository, source: SqlServerPdmRepository, *, configuration_revision: int,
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
        project.files.append(PdmImportedCatalogFile.model_validate(_model_fields(row, PdmImportedCatalogFile)))
    return publish_catalog_snapshot(repository, PdmCatalogSnapshotRequest(
        snapshot_id='pdm-initial-import', revision=1, projects=list(project_rows.values()),
    ), initial_only=True, configuration_revision=configuration_revision)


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


def update_catalog_files(
    repository: PostgresPdmCatalogRepository, update: PdmCatalogFilesRequest,
) -> PdmCatalogFilesReceipt:
    document_ids: set[str] = set()
    projects: dict[str, dict[str, object]] = {}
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
            project_name, *directories = item.catalog_path.split('/')
            project: dict[str, object] = {
                'project_id': item.project_id, 'project_name': project_name, 'ship_no': item.ship_no,
            }
            if projects.setdefault(item.project_id, project) != project:
                raise PdmCatalogValidationError(f'files[{index}]: inconsistent project name or ship number')
            creations.append(CatalogFileCreation(item.project_id, item.document_id, item.document_no,
                                                 directories, payload))
        else:
            replacements.append(CatalogFileReplacement(item.project_id, item.document_id, item.old_version_id, payload))

    fingerprint = _payload_hash({
        'request_id': update.request_id,
        'files': [item.model_dump(mode='json', exclude=_DOCUMENT_DETAILS - item.model_fields_set)
                  for item in update.files],
    })
    repository.apply_file_changes(update.request_id, fingerprint, creations, replacements, list(projects.values()))
    return PdmCatalogFilesReceipt(request_id=update.request_id, created_count=len(creations),
                                  updated_count=len(replacements))
