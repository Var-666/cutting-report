from dataclasses import replace
from typing import Any, LiteralString, Sequence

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


def _publication_revision(connection: StateConnection, request_id: str, revision: int, payload_hash: str) -> int | None:
    receipt = connection.execute(
        'SELECT revision, payload_hash FROM pdm_catalog_snapshots WHERE snapshot_id=%s', (request_id,),
    ).fetchone()
    if receipt is not None:
        if receipt['revision'] != revision or receipt['payload_hash'] != payload_hash:
            raise CatalogSnapshotConflict('SNAPSHOT_ID_CONFLICT')
        return None
    latest = connection.execute('SELECT COALESCE(max(revision), 0) AS revision FROM pdm_catalog_snapshots').fetchone()
    assert latest is not None
    if revision <= latest['revision']:
        raise CatalogSnapshotConflict('STALE_REVISION')
    return latest['revision']


FILE_FROM = '''FROM pdm_catalog_files f
    JOIN pdm_catalog_directories c USING (project_id, catalog_id)
    JOIN pdm_catalog_projects p USING (project_id)'''
FILE_COLUMNS = '''f.payload || jsonb_build_object(
    'project_name', p.project_name, 'ship_no', p.ship_no,
    'catalog_title', c.title, 'catalog_parent_id', c.parent_id,
    'catalog_type', c.payload->'catalog_type', 'classification_type', c.payload->'classification_type'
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


class PostgresPdmCatalogRepository(PostgresRepository):
    mode = 'postgres'

    def __init__(self, settings: Settings, database: PostgresDatabase) -> None:
        super().__init__(database)
        self.settings = settings

    def has_snapshot(self) -> bool:
        with self.connect() as connection:
            return connection.execute('SELECT 1 FROM pdm_catalog_snapshots LIMIT 1').fetchone() is not None

    def publish(self, snapshot_id: str, revision: int, payload_hash: str, projects: list[dict[str, Any]],
                directories: list[dict[str, Any]], files: list[dict[str, Any]]) -> None:
        project_ids = {row['project_id'] for row in projects}
        directory_ids = {(row['project_id'], row['catalog_id']) for row in directories}
        document_ids = {row['document_id'] for row in files}
        with self.connect() as connection:
            lock_key(connection, CATALOG_PUBLICATION_LOCK)
            current_revision = _publication_revision(connection, snapshot_id, revision, payload_hash)
            if current_revision is None:
                return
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
            connection.execute('''INSERT INTO pdm_catalog_projects (project_id, project_name, ship_no, payload)
                SELECT item->>'project_id', item->>'project_name', item->>'ship_no', item
                FROM jsonb_array_elements(%s) AS item''', (Jsonb(projects),))
            connection.execute('''INSERT INTO pdm_catalog_directories (project_id, catalog_id, parent_id, title, sort_sn, payload)
                SELECT item->>'project_id', item->>'catalog_id', item->>'parent_id', item->>'title',
                       (item->>'sort_sn')::double precision, item
                FROM jsonb_array_elements(%s) AS item''', (Jsonb(directories),))
            connection.execute('''INSERT INTO pdm_catalog_files (document_id, project_id, catalog_id, document_no, version_id, payload)
                SELECT item->>'document_id', item->>'project_id', item->>'catalog_id', item->>'document_no', item->>'version_id', item
                FROM jsonb_array_elements(%s) AS item''', (Jsonb(files),))
            connection.execute('INSERT INTO pdm_catalog_snapshots VALUES (%s,%s,%s)', (snapshot_id, revision, payload_hash))

    def update_files(self, request_id: str, revision: int, payload_hash: str, files: list[dict[str, Any]]) -> None:
        with self.connect() as connection:
            lock_key(connection, CATALOG_PUBLICATION_LOCK)
            current_revision = _publication_revision(connection, request_id, revision, payload_hash)
            if current_revision is None:
                return
            if not current_revision:
                raise CatalogSnapshotConflict('FULL_SNAPSHOT_REQUIRED')
            if revision != current_revision + 1:
                raise CatalogSnapshotConflict('REVISION_GAP')
            document_ids = [item['document_id'] for item in files]
            current = {row['document_id']: row for row in connection.execute('''
                SELECT document_id, project_id, version_id FROM pdm_catalog_files WHERE document_id=ANY(%s)
            ''', (document_ids,))}
            for item in files:
                document_id = item['document_id']
                row = current.get(document_id)
                if row is None or row['project_id'] != item['project_id']:
                    raise CatalogSnapshotConflict(f'FILE_NOT_IN_CATALOG:{document_id}')
                if row['version_id'] != item['expected_version_id']:
                    raise CatalogSnapshotConflict(f'FILE_VERSION_CONFLICT:{document_id}')

            for row in connection.execute('''
                SELECT d.document_id, d.status, d.stage, d.sent_at, d.processing_finished_at
                FROM cutting_dispatches d
                JOIN pdm_catalog_files f ON f.document_id=d.document_id AND f.version_id=d.version_id
                WHERE d.document_id=ANY(%s) AND d.is_simulation=0
                ORDER BY d.dispatch_id
                FOR SHARE OF d
            ''', (document_ids,)):
                document_id = row['document_id']
                if row['processing_finished_at']:
                    raise CatalogSnapshotConflict(f'OLD_VERSION_STARTED:{document_id}')
                if row['status'] in {'sent', 'pushing'} or (row['sent_at'] and row['status'] != 'cancelled'):
                    raise CatalogSnapshotConflict(f'OLD_DISPATCH_ACTIVE:{document_id}')
                if row['stage'] in {'upload_unknown', 'assign_unknown', 'cancel_unknown'} or (
                    row['status'] == 'push_failed' and row['stage'] is None
                ):
                    raise CatalogSnapshotConflict(f'OLD_DISPATCH_UNCONFIRMED:{document_id}')

            connection.execute('''UPDATE pdm_catalog_files AS f
                SET version_id = item->>'version_id',
                    payload = f.payload || (item - 'project_id' - 'document_id' - 'expected_version_id')
                FROM jsonb_array_elements(%s) AS item
                WHERE f.document_id=item->>'document_id' ''', (Jsonb(files),))
            connection.execute('INSERT INTO pdm_catalog_snapshots VALUES (%s,%s,%s)', (request_id, revision, payload_hash))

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
            row = connection.execute(f'SELECT {FILE_COLUMNS} {FILE_FROM} WHERE f.document_id=%s', (document_id,)).fetchone()
        return row['item'] if row else None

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
