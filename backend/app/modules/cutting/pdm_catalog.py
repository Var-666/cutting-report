from collections import defaultdict
from hashlib import sha256
import json

from pydantic import BaseModel

from app.database.pdm_catalog import PostgresPdmCatalogRepository
from app.modules.cutting.pdm_catalog_contracts import (
    PdmCatalogFilesReceipt, PdmCatalogFilesRequest, PdmCatalogSnapshotReceipt, PdmCatalogSnapshotRequest,
)


class PdmCatalogValidationError(ValueError):
    pass


def _payload_hash(payload: BaseModel) -> str:
    serialized = json.dumps(payload.model_dump(mode='json'), sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return sha256(serialized.encode()).hexdigest()


def publish_catalog_snapshot(
    repository: PostgresPdmCatalogRepository, snapshot: PdmCatalogSnapshotRequest,
) -> PdmCatalogSnapshotReceipt:
    projects, directories, files = [], [], []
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

    repository.publish(snapshot.snapshot_id, snapshot.revision, _payload_hash(snapshot), projects, directories, files)
    return PdmCatalogSnapshotReceipt(snapshot_id=snapshot.snapshot_id, revision=snapshot.revision)


def update_catalog_files(
    repository: PostgresPdmCatalogRepository, update: PdmCatalogFilesRequest,
) -> PdmCatalogFilesReceipt:
    document_ids: set[str] = set()
    for index, item in enumerate(update.files):
        if item.document_id in document_ids:
            raise PdmCatalogValidationError(f'files[{index}].document_id: duplicate document ID')
        document_ids.add(item.document_id)
    # All fields on this model after its keys describe the replacement version.
    # Serializing omitted fields as null keeps metadata from the previous version out of the new one.
    files = [item.model_dump(mode='json') for item in update.files]
    repository.update_files(update.request_id, update.revision, _payload_hash(update), files)
    return PdmCatalogFilesReceipt(request_id=update.request_id, revision=update.revision, updated_count=len(files))
