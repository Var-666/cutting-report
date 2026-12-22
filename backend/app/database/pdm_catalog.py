# pyright: strict

from dataclasses import dataclass, replace
from typing import Any, LiteralString, Sequence
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.config import Settings
from app.database.condition_fields import fields_for
from app.database.condition_query import compile_conditions, prepare_sort
from app.database.postgres import PostgresDatabase, PostgresRepository, lock_key, StateConnection
from app.models.conditions import ConditionError, ConditionGroup, FieldSpec, SortRule


class CatalogSnapshotConflict(ValueError):
    pass


class CatalogSnapshotOmission(ValueError):
    pass


CATALOG_PUBLICATION_LOCK = 'pdm-catalog-publication'


@dataclass(frozen=True, slots=True)
class CatalogFileCreation:
    project_id: str
    document_id: str
    document_no: str
    catalog_path: list[str]
    payload: dict[str, object]


@dataclass(frozen=True, slots=True)
class CatalogFileReplacement:
    project_id: str
    document_id: str
    old_version_id: str
    payload: dict[str, object]


def _publication_revision(
    connection: StateConnection, request_id: str, payload_hash: str, revision: int | None = None,
) -> int | None:
    receipt = connection.execute(
        'SELECT revision, payload_hash FROM pdm_catalog_snapshots WHERE snapshot_id=%s', (request_id,),
    ).fetchone()
    if receipt is not None:
        if receipt['payload_hash'] != payload_hash or (revision is not None and receipt['revision'] != revision):
            raise CatalogSnapshotConflict('SNAPSHOT_ID_CONFLICT')
        return None
    latest = connection.execute('SELECT COALESCE(max(revision), 0) AS revision FROM pdm_catalog_snapshots').fetchone()
    assert latest is not None
    if revision is not None and revision <= latest['revision']:
        raise CatalogSnapshotConflict('STALE_REVISION')
    return latest['revision']


FILE_FROM = '''FROM pdm_catalog_files f
    JOIN pdm_catalog_directories c USING (project_id, catalog_id)
    JOIN pdm_catalog_projects p USING (project_id)'''
FILE_COLUMNS = '''f.payload || jsonb_build_object(
    'project_name', p.project_name, 'ship_no', p.ship_no,
    'catalog_title', c.title, 'catalog_parent_id', c.parent_id,
    'catalog_type', c.payload->'catalog_type', 'classification_type', c.payload->'classification_type',
    'pbs_info', f.payload->'pbs_info', 'operator', f.payload->'operator',
    'operator_job_no', f.payload->'operator_job_no', 'operate_time', f.payload->'operate_time'
) AS item'''


def postgres_file_suffix(column: LiteralString) -> LiteralString:
    basename = f"regexp_replace(replace(rtrim({column}), chr(92), '/'), '^.*/', '')"
    return f"lower(substring({basename} from '.([.][^.]+)$'))"


FILE_FORMAT = "COALESCE({}, {})".format(
    postgres_file_suffix("f.document_no"), postgres_file_suffix("f.payload->>'file_path'"),
)

SEARCH_COLUMNS: dict[str, LiteralString] = {
    'document_id': 'f.document_id', 'project_id': 'f.project_id', 'catalog_id': 'f.catalog_id',
    'catalog_title': 'c.title', 'catalog_parent_id': 'c.parent_id',
    'catalog_type': "c.payload->>'catalog_type'", 'classification_type': "c.payload->>'classification_type'",
    'ship_no': 'p.ship_no', 'project_name': 'p.project_name',
    'document_no': 'f.document_no', 'version_id': 'f.version_id',
}


def _search_column(field: FieldSpec) -> LiteralString:
    key = field.source_key or field.key
    return SEARCH_COLUMNS.get(key, f"f.payload->>'{key}'")


def _search_field(field: FieldSpec) -> FieldSpec:
    column = _search_column(field)
    if field.type == 'date':
        column = f'left({column}, 10)'
    elif field.type == 'number':
        column = f"(CASE WHEN ({column}) ~ '^[+-]?[0-9]{{1,30}}([.][0-9]{{1,30}})?$' THEN ({column})::numeric END)"
    return replace(field, expression=column)


INSERT_PROJECTS = '''INSERT INTO pdm_catalog_projects (project_id, project_name, ship_no, payload)
    SELECT item->>'project_id', item->>'project_name', item->>'ship_no', item
    FROM jsonb_array_elements(%s) AS item'''


def _insert_directories(connection: StateConnection, directories: list[dict[str, object]]) -> None:
    connection.execute('''INSERT INTO pdm_catalog_directories (project_id, catalog_id, parent_id, title, sort_sn, payload)
        SELECT item->>'project_id', item->>'catalog_id', item->>'parent_id', item->>'title',
               (item->>'sort_sn')::double precision, item
        FROM jsonb_array_elements(%s) AS item''', (Jsonb(directories),))


def _insert_files(connection: StateConnection, files: list[dict[str, object]], revision: int) -> None:
    # A full catalog can exceed PostgreSQL's limit for a single JSONB array.
    with connection.cursor() as cursor, cursor.copy('''COPY pdm_catalog_files
        (document_id, project_id, catalog_id, document_no, version_id, payload, catalog_revision) FROM STDIN''') as rows:
        for file in files:
            rows.write_row((file['document_id'], file['project_id'], file['catalog_id'],
                            file['document_no'], file['version_id'], Jsonb(file), revision))


DirectoryIndex = dict[tuple[str | None, str], list[str]]


def _project_directories(connection: StateConnection, project_id: str) -> tuple[str | None, DirectoryIndex]:
    project = connection.execute('SELECT project_name FROM pdm_catalog_projects WHERE project_id=%s', (project_id,)).fetchone()
    if project is None:
        raise CatalogSnapshotConflict(f'PROJECT_NOT_IN_CATALOG:{project_id}')
    rows = connection.execute("""
        SELECT catalog_id, parent_id, title, payload->'is_project_root' AS is_project_root
        FROM pdm_catalog_directories WHERE project_id=%s
    """, (project_id,)).fetchall()
    index: DirectoryIndex = {}
    roots: list[tuple[str, str, bool | None]] = []
    for row in rows:
        catalog_id: str = row['catalog_id']
        parent_id: str | None = row['parent_id']
        title: str = row['title'].strip()
        index.setdefault((parent_id, title), []).append(catalog_id)
        if parent_id is None:
            roots.append((catalog_id, title, row['is_project_root']))
    # The file browser hides a single project-named root when it has children.
    if len(roots) == 1:
        root_id, title, is_project_root = roots[0]
        if (is_project_root is not False and title == project['project_name'].strip()
                and any(parent_id == root_id for parent_id, _ in index)):
            return root_id, index
    return None, index


def _create_files(connection: StateConnection, creations: list[CatalogFileCreation], revision: int) -> None:
    projects: dict[str, tuple[str | None, DirectoryIndex]] = {}
    directories: list[dict[str, object]] = []
    files: list[dict[str, object]] = []
    for item in creations:
        if item.project_id not in projects:
            projects[item.project_id] = _project_directories(connection, item.project_id)
        catalog_id, index = projects[item.project_id]
        for title in item.catalog_path:
            key = (catalog_id, title)
            siblings = index.get(key, [])
            if len(siblings) > 1:
                raise CatalogSnapshotConflict(f'AMBIGUOUS_CATALOG_PATH:{item.document_id}')
            if not siblings:
                new_id = uuid4().hex
                directories.append({'project_id': item.project_id, 'catalog_id': new_id,
                                    'parent_id': catalog_id, 'title': title, 'is_project_root': False})
                index[key] = siblings = [new_id]
            catalog_id = siblings[0]
        files.append({**item.payload, 'project_id': item.project_id, 'catalog_id': catalog_id,
                      'document_id': item.document_id, 'document_no': item.document_no})
    if directories:
        _insert_directories(connection, directories)
    _insert_files(connection, files, revision)


class PostgresPdmCatalogRepository(PostgresRepository):
    mode = 'postgres'

    def __init__(self, settings: Settings, database: PostgresDatabase) -> None:
        super().__init__(database)
        self.settings = settings

    def has_snapshot(self) -> bool:
        with self.connect() as connection:
            return connection.execute('SELECT 1 FROM pdm_catalog_snapshots LIMIT 1').fetchone() is not None

    def publish(self, snapshot_id: str, revision: int, payload_hash: str, projects: list[dict[str, object]],
                directories: list[dict[str, object]], files: list[dict[str, object]], *,
                initial_only: bool = False, configuration_revision: int | None = None) -> None:
        project_ids = {row['project_id'] for row in projects}
        directory_ids = {(row['project_id'], row['catalog_id']) for row in directories}
        document_ids = {row['document_id'] for row in files}
        with self.connect() as connection:
            lock_key(connection, CATALOG_PUBLICATION_LOCK)
            current_revision = _publication_revision(connection, snapshot_id, payload_hash, revision)
            if current_revision is None:
                return
            if current_revision and initial_only:
                raise CatalogSnapshotConflict('CATALOG_ALREADY_INITIALIZED')
            if current_revision:
                if any(row['project_id'] not in project_ids for row in connection.execute(
                    'SELECT project_id FROM pdm_catalog_projects'
                )):
                    raise CatalogSnapshotOmission('projects: existing project omitted')
                if any((row['project_id'], row['catalog_id']) not in directory_ids for row in connection.execute(
                    'SELECT project_id, catalog_id FROM pdm_catalog_directories'
                )):
                    raise CatalogSnapshotOmission('projects.catalogs: existing directory omitted')
                if any(row['document_id'] not in document_ids for row in connection.execute(
                    'SELECT document_id FROM pdm_catalog_files'
                )):
                    raise CatalogSnapshotOmission('projects.files: existing document omitted')

            connection.execute('DELETE FROM pdm_catalog_files')
            connection.execute('DELETE FROM pdm_catalog_directories')
            connection.execute('DELETE FROM pdm_catalog_projects')
            connection.execute(INSERT_PROJECTS, (Jsonb(projects),))
            _insert_directories(connection, directories)
            _insert_files(connection, files, revision)
            if configuration_revision is not None:
                configuration = connection.execute('''SELECT revision FROM business_configuration
                    WHERE singleton=1 AND verified_at IS NOT NULL FOR SHARE''').fetchone()
                if configuration is None or configuration['revision'] != configuration_revision:
                    raise CatalogSnapshotConflict('IMPORT_CONFIGURATION_CHANGED')
            connection.execute('INSERT INTO pdm_catalog_snapshots VALUES (%s,%s,%s)', (snapshot_id, revision, payload_hash))

    def apply_file_changes(self, request_id: str, payload_hash: str, creations: list[CatalogFileCreation],
                           replacements: list[CatalogFileReplacement], projects: list[dict[str, object]]) -> None:
        with self.connect() as connection:
            lock_key(connection, CATALOG_PUBLICATION_LOCK)
            current_revision = _publication_revision(connection, request_id, payload_hash)
            if current_revision is None:
                return
            if not current_revision:
                raise CatalogSnapshotConflict('FULL_SNAPSHOT_REQUIRED')
            document_ids = [item.document_id for item in (*creations, *replacements)]
            current = {row['document_id']: row for row in connection.execute('''
                SELECT document_id, project_id, version_id FROM pdm_catalog_files WHERE document_id=ANY(%s)
            ''', (document_ids,))}
            for creation in creations:
                if creation.document_id in current:
                    raise CatalogSnapshotConflict(f'FILE_ALREADY_IN_CATALOG:{creation.document_id}')
            for replacement in replacements:
                row = current.get(replacement.document_id)
                if row is None or row['project_id'] != replacement.project_id:
                    raise CatalogSnapshotConflict(f'FILE_NOT_IN_CATALOG:{replacement.document_id}')
                if row['version_id'] != replacement.old_version_id:
                    raise CatalogSnapshotConflict(f'FILE_VERSION_CONFLICT:{replacement.document_id}')

            if replacements:
                self._replace_files(connection, replacements, current_revision + 1)
            if projects:
                connection.execute(INSERT_PROJECTS + ' ON CONFLICT (project_id) DO NOTHING', (Jsonb(projects),))
            if creations:
                _create_files(connection, creations, current_revision + 1)
            connection.execute('INSERT INTO pdm_catalog_snapshots VALUES (%s,%s,%s)',
                               (request_id, current_revision + 1, payload_hash))

    @staticmethod
    def _replace_files(connection: StateConnection, replacements: list[CatalogFileReplacement], revision: int) -> None:
        replaced_ids = [item.document_id for item in replacements]
        for row in connection.execute('''
            SELECT d.document_id, d.status, d.stage, d.sent_at, d.processing_finished_at
            FROM cutting_dispatches d
            JOIN pdm_catalog_files f ON f.document_id=d.document_id AND f.version_id=d.version_id
            WHERE d.document_id=ANY(%s) AND d.is_simulation=0
            ORDER BY d.dispatch_id
            FOR SHARE OF d
        ''', (replaced_ids,)):
            document_id = row['document_id']
            if row['processing_finished_at']:
                raise CatalogSnapshotConflict(f'OLD_VERSION_STARTED:{document_id}')
            if row['status'] in {'sent', 'pushing'} or (row['sent_at'] and row['status'] != 'cancelled'):
                raise CatalogSnapshotConflict(f'OLD_DISPATCH_ACTIVE:{document_id}')
            if row['stage'] in {'upload_unknown', 'assign_unknown', 'cancel_unknown'} or (
                row['status'] == 'push_failed' and row['stage'] is None
            ):
                raise CatalogSnapshotConflict(f'OLD_DISPATCH_UNCONFIRMED:{document_id}')

        payloads = [{**item.payload, 'document_id': item.document_id} for item in replacements]
        connection.execute('''UPDATE pdm_catalog_files AS f
            SET catalog_revision = %s, version_id = item->>'version_id', payload = f.payload || (item - 'document_id')
            FROM jsonb_array_elements(%s) AS item
            WHERE f.document_id=item->>'document_id' ''', (revision, Jsonb(payloads)))

    def list_projects(self, keyword: str = '', limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as connection:
            pattern = f'%{keyword.strip()}%'
            rows = connection.execute('''SELECT payload FROM pdm_catalog_projects
                WHERE ship_no ILIKE %s OR project_name ILIKE %s
                ORDER BY ship_no, project_id LIMIT %s''', (pattern, pattern, limit)).fetchall()
        return [row['payload'] for row in rows]

    def list_catalogs(self, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute('''SELECT payload FROM pdm_catalog_directories WHERE project_id=%s
                ORDER BY COALESCE(sort_sn, 0), title, catalog_id''', (project_id,)).fetchall()
        return [row['payload'] for row in rows]

    def get_file(self, document_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(f'SELECT {FILE_COLUMNS}, f.catalog_revision {FILE_FROM} WHERE f.document_id=%s', (document_id,)).fetchone()
        return {**row['item'], 'catalog_revision': row['catalog_revision']} if row else None

    def _list_files(self, where: LiteralString, parameters: Sequence[Any], order: LiteralString, page: int, page_size: int) -> tuple[list[dict[str, Any]], int]:
        offset = (page - 1) * page_size
        with self.connect(repeatable_read=True) as connection:
            count = connection.execute(f'SELECT count(*) AS total {FILE_FROM} WHERE {where}', parameters).fetchone()
            rows = connection.execute(f'''SELECT {FILE_COLUMNS} {FILE_FROM} WHERE {where}
                ORDER BY {order}, f.document_id LIMIT %s OFFSET %s''', (*parameters, page_size, offset)).fetchall()
        return [row['item'] for row in rows], count['total'] if count else 0

    def list_file_formats(self, project_id: str, catalog_id: str) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(f'''SELECT DISTINCT {FILE_FORMAT} AS file_format
                FROM pdm_catalog_files f WHERE f.project_id=%s AND f.catalog_id=%s
                ORDER BY file_format''', (project_id, catalog_id)).fetchall()
        return [row['file_format'] for row in rows if row['file_format']]

    def list_files(self, project_id: str, *, catalog_id: str | None, status: str, keyword: str,
                   page: int, page_size: int, file_format: str = "") -> tuple[list[dict[str, Any]], int]:
        clauses: list[LiteralString] = ['f.project_id=%s']
        parameters = [project_id]
        if catalog_id:
            clauses.append('f.catalog_id=%s')
            parameters.append(catalog_id)
        if file_format:
            clauses.append(f'{FILE_FORMAT} = %s')
            parameters.append(file_format)
        if keyword.strip():
            clauses.append("(f.document_no ILIKE %s OR f.payload->>'pbs_info' ILIKE %s OR c.title ILIKE %s)")
            parameters.extend([f'%{keyword.strip()}%'] * 3)
        if status == 'pending':
            clauses.append("COALESCE(btrim(f.payload->>'custom6'), '') = ''")
        elif status in {'sent', 'failed'}:
            clauses.append("f.payload->>'custom6' = %s")
            parameters.append(self.settings.file_status_sent_value if status == 'sent' else self.settings.file_status_failed_value)
        return self._list_files(' AND '.join(clauses), parameters, 'c.title, f.document_no', page, page_size)

    def search_files(self, filters: ConditionGroup, *, page: int, page_size: int,
                     sort: Sequence[SortRule] = ()) -> tuple[list[dict[str, Any]], int]:
        if not filters.rules:
            raise ConditionError('请至少添加一条检索条件，不允许无条件检索全部文件')
        fields = tuple(_search_field(field) for field in fields_for('cutting_files', self.settings))
        where, parameters = compile_conditions(filters, fields, postgres=True)
        orders = prepare_sort(sort, 'cutting_files', self.settings)
        order = ', '.join(f'{_search_field(field).expression if field.type == "number" else _search_column(field)} {direction}'
                          for field, direction in orders) or 'c.title, f.document_no'
        return self._list_files(where, parameters, order, page, page_size)
