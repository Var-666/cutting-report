from __future__ import annotations

from typing import Any, Callable, Protocol
from threading import Lock
from time import monotonic

from app.core.sql_capacity import sql_identity
from app.core.file_names import file_suffix
from app.config import Settings
from app.database.sqlserver import SqlServerClient
from app.models.conditions import ConditionError, ConditionGroup, prepare
from app.database.condition_fields import fields_for, sort_expression
from app.database.condition_query import compile_conditions, matches_conditions, prepare_sort, sort_mock_rows


class PdmRepository(Protocol):
    mode: str

    def list_projects(self, keyword: str = "", limit: int = 100) -> list[dict[str, Any]]: ...

    def list_catalogs(self, project_id: str) -> list[dict[str, Any]]: ...

    def list_file_formats(self, project_id: str, catalog_id: str) -> list[str]: ...

    def list_files(
        self,
        project_id: str,
        *,
        catalog_id: str | None,
        status: str,
        keyword: str,
        page: int,
        page_size: int,
        file_format: str = "",
    ) -> tuple[list[dict[str, Any]], int]: ...

    def get_file(self, document_id: str) -> dict[str, Any] | None: ...

    def search_files(self, filters: ConditionGroup, *, page: int, page_size: int, sort=()) -> tuple[list[dict[str, Any]], int]: ...


def sqlserver_file_suffix(column: str) -> str:
    trimmed = f"RTRIM({column})"
    basename = f"RIGHT({trimmed}, CHARINDEX('/', REVERSE(REPLACE({trimmed}, NCHAR(92), '/')) + '/') - 1)"
    suffix_length = f"CHARINDEX('.', REVERSE({basename}))"
    return (f"CASE WHEN {suffix_length} BETWEEN 2 AND LEN({basename}) - 1 "
            f"THEN LOWER(RIGHT({basename}, {suffix_length})) END")


class SqlServerPdmRepository:
    mode = "sqlserver"
    DIRECTORY_CACHE_SECONDS = 300
    PROJECT_SELECT = '''SELECT ID AS project_id, ProjectInfoName AS project_name, ShipNo AS ship_no, State AS state
        FROM dbo.BasicConfig_ProjectInfo'''
    DOCUMENT_FORMAT = sqlserver_file_suffix("a.DocumentNo")
    FILE_FORMAT = f"COALESCE({DOCUMENT_FORMAT}, {sqlserver_file_suffix('physical.FilePath')})"

    FILE_COLUMNS = """
        a.ID AS document_id,
        a.ProjectInfoID AS project_id,
        p.ProjectInfoName AS project_name,
        p.ShipNo AS ship_no,
        a.FileID AS catalog_id,
        c.Title AS catalog_title,
        c.ParentID AS catalog_parent_id,
        c.Type AS catalog_type,
        c.ClassificationType AS classification_type,
        a.VersionID AS version_id,
        v.Version AS version,
        a.DocumentNo AS document_no,
        a.DocumentCName AS document_cname,
        a.DocumentEName AS document_ename,
        a.DocumentState AS document_state,
        a.PBSInfo AS pbs_info,
        a.Operator AS operator,
        a.OperatorJobNo AS operator_job_no,
        a.OperateTime AS operate_time,
        a.Custom1 AS operation_type,
        a.Custom2 AS downloaded_by,
        a.Custom3 AS downloaded_by_job_no,
        a.Custom4 AS downloaded_at,
        a.Custom5 AS downloaded_version,
        a.Custom6 AS custom6,
        physical.physical_file_id,
        physical.physical_version_id,
        physical.VersionNo AS physical_version_no,
        physical.FileType AS physical_file_type,
        physical.FileName AS physical_file_name,
        physical.FileDate AS physical_file_date,
        physical.FileOperator AS physical_file_operator,
        physical.FileOperatorJobNo AS physical_file_operator_job_no,
        physical.PageSize AS physical_page_size,
        physical.VersionCode AS physical_version_code,
        physical.physical_file_count,
        physical.FilePath AS file_path
    """

    DOCUMENT_FROM = """
        FROM dbo.PDM_DesignDocumentInfo AS a
        JOIN dbo.PDM_NCDocumentCatalog AS c ON a.FileID = c.ID
    """
    PROJECT_JOIN = """
        LEFT JOIN dbo.BasicConfig_ProjectInfo AS p ON a.ProjectInfoID = p.ID
    """
    VERSION_JOIN = """
        LEFT JOIN dbo.JDDR_PDM_NCDocumentVersion_Data AS v ON a.VersionID = v.ID
    """
    PHYSICAL_APPLY_SQL = """
        OUTER APPLY (
            SELECT TOP (1)
                f.ID AS physical_file_id,
                f.VersionID AS physical_version_id,
                f.VersionNo,
                f.FileType,
                f.FileName,
                f.FileDate,
                f.FileOperator,
                f.FileOperatorJobNo,
                f.PageSize,
                f.VersionCode,
                COUNT(*) OVER () AS physical_file_count,
                f.FilePath
            FROM dbo.PDM_DocumentFileInfo AS f
            WHERE f.DocumentID = a.ID
              AND (f.VersionID = a.VersionID OR (f.VersionID IS NULL AND a.VersionID IS NULL))
              {extra_condition}
            ORDER BY f.VersionNo DESC, f.FilePath, f.ID
        ) AS physical
    """
    PHYSICAL_APPLY = PHYSICAL_APPLY_SQL.format(extra_condition="")
    FORMAT_PATH_APPLY = PHYSICAL_APPLY_SQL.format(extra_condition=f"AND ({DOCUMENT_FORMAT}) IS NULL")
    FILE_FROM = DOCUMENT_FROM + PROJECT_JOIN + VERSION_JOIN + PHYSICAL_APPLY

    def _fetch_all(self, sql, parameters):
        with sql_identity(None):
            return self.client.fetch_all(sql, parameters)

    def __init__(self, settings: Settings, *, client: SqlServerClient) -> None:
        self.settings = settings
        self.client = client
        self._count_cache: dict[tuple, tuple[float, int]] = {}
        self._count_cache_lock = Lock()
        self._count_query_locks = [Lock() for _ in range(16)]
        self._directory_cache: dict[tuple, tuple[float, tuple[dict[str, Any], ...]]] = {}
        self._directory_cache_lock = Lock()
        self._directory_query_locks = [Lock() for _ in range(16)]

    def _cached_directory_rows(
        self,
        key: tuple,
        loader: Callable[[], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """Cache stable project/catalog rows and coalesce duplicate misses."""
        with self._directory_query_locks[hash(key) % len(self._directory_query_locks)]:
            now = monotonic()
            with self._directory_cache_lock:
                cached = self._directory_cache.get(key)
                if cached and cached[0] > now:
                    return [dict(row) for row in cached[1]]
            rows = tuple(dict(row) for row in loader())
            with self._directory_cache_lock:
                self._directory_cache = {
                    cache_key: value
                    for cache_key, value in self._directory_cache.items()
                    if value[0] > now
                }
                self._directory_cache[key] = (
                    monotonic() + self.DIRECTORY_CACHE_SECONDS,
                    rows,
                )
                while len(self._directory_cache) > 256:
                    self._directory_cache.pop(next(iter(self._directory_cache)))
            return [dict(row) for row in rows]

    def _search_from(self, where_sql: str) -> str:
        # Only server-owned, validated expressions appear here. Literal values
        # remain bound parameters, so they cannot influence join selection.
        source = self.DOCUMENT_FROM
        if "p." in where_sql:
            source += self.PROJECT_JOIN
        if "v." in where_sql:
            source += self.VERSION_JOIN
        if "physical." in where_sql:
            source += self.PHYSICAL_APPLY
        return source

    def _search_count(self, source: str, where_sql: str, parameters: tuple, *, refresh: bool) -> int:
        key = (source, where_sql, parameters)
        # Bounded striped locks coalesce adjacent-page requests without retaining
        # an unbounded lock for each set of user-supplied conditions.
        with self._count_query_locks[hash(key) % len(self._count_query_locks)]:
            now = monotonic()
            with self._count_cache_lock:
                cached = self._count_cache.get(key)
                if not refresh and cached and cached[0] > now:
                    return cached[1]
            row = self._fetch_all(
                f"SELECT COUNT(*) AS total {source} WHERE {where_sql}", parameters
            )[0]
            total = int(row["total"] or 0)
            with self._count_cache_lock:
                self._count_cache = {k: v for k, v in self._count_cache.items() if v[0] > now}
                self._count_cache[key] = (monotonic() + 60, total)
                while len(self._count_cache) > 128:
                    self._count_cache.pop(next(iter(self._count_cache)))
            return total

    def initial_catalog_rows(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        projects = self._fetch_all(f'{self.PROJECT_SELECT} ORDER BY ID', ())
        directories = self._fetch_all('''
            SELECT c.ProjectInfoID AS project_id, c.ID AS catalog_id, parent.ID AS parent_id,
                   c.Title AS title, c.Type AS catalog_type, c.ClassificationType AS classification_type,
                   c.SortSN AS sort_sn
            FROM dbo.PDM_NCDocumentCatalog AS c
            JOIN dbo.BasicConfig_ProjectInfo AS p ON p.ID = c.ProjectInfoID
            LEFT JOIN dbo.PDM_NCDocumentCatalog AS parent
              ON parent.ID = c.ParentID AND parent.ProjectInfoID = c.ProjectInfoID
            ORDER BY c.ProjectInfoID, c.ID
        ''', ())
        files = self._fetch_all(f'''
            SELECT {self.FILE_COLUMNS}
            {self.FILE_FROM}
            WHERE p.ID IS NOT NULL AND c.ProjectInfoID = a.ProjectInfoID
              AND a.VersionID IS NOT NULL
              AND NULLIF(LTRIM(RTRIM(a.DocumentNo)), '') IS NOT NULL
              AND NULLIF(LTRIM(RTRIM(physical.FilePath)), '') IS NOT NULL
            ORDER BY a.ProjectInfoID, a.ID
        ''', ())
        return projects, directories, files

    def projects_by_id(self, project_ids: list[str]) -> list[dict[str, Any]]:
        markers = ', '.join('?' for _ in project_ids)
        return self._fetch_all(f'{self.PROJECT_SELECT} WHERE CONVERT(nvarchar(128), ID) IN ({markers})',
                               tuple(project_ids))

    def list_projects(self, keyword: str = "", limit: int = 100) -> list[dict[str, Any]]:
        cleaned = keyword.strip()
        pattern = f"%{cleaned}%"
        keyword_clause = (
            "AND (ShipNo LIKE ? OR ProjectInfoName LIKE ?)" if cleaned else ""
        )
        parameters = (pattern, pattern, limit) if cleaned else (limit,)
        return self._cached_directory_rows(
            ("projects", cleaned, limit),
            lambda: self._fetch_all(
                f"""
                SELECT ID AS project_id,
                       ShipNo AS ship_no,
                       ProjectInfoName AS project_name,
                       State AS state
                FROM dbo.BasicConfig_ProjectInfo
                WHERE State IN (N'待生效', N'规划', N'结束', N'开工', N'生效', N'已进坞', N'已下水')
                  {keyword_clause}
                ORDER BY ShipNo
                OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY
                """,
                parameters,
            ),
        )

    def list_catalogs(self, project_id: str) -> list[dict[str, Any]]:
        return self._cached_directory_rows(
            ("catalogs", str(project_id)),
            lambda: self._fetch_all(
                """
                SELECT ID AS catalog_id,
                       ProjectInfoID AS project_id,
                       ParentID AS parent_id,
                       Type AS catalog_type,
                       Title AS title,
                       SortSN AS sort_sn
                FROM dbo.PDM_NCDocumentCatalog
                WHERE ProjectInfoID = ?
                ORDER BY COALESCE(SortSN, 0), Title
                """,
                (project_id,),
            ),
        )

    def _filters(
        self,
        *,
        project_id: str | None = None,
        document_id: str | None = None,
        catalog_id: str | None = None,
        status: str = "all",
        keyword: str = "",
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if project_id:
            clauses.append("a.ProjectInfoID = ?")
            parameters.append(project_id)
        if document_id:
            clauses.append("a.ID = ?")
            parameters.append(document_id)
        if catalog_id:
            clauses.append("a.FileID = ?")
            parameters.append(catalog_id)
        cleaned = keyword.strip()
        if cleaned:
            pattern = f"%{cleaned}%"
            clauses.append(
                "(a.DocumentNo LIKE ? OR a.PBSInfo LIKE ? OR c.Title LIKE ?)"
            )
            parameters.extend((pattern, pattern, pattern))
        if status == "pending":
            clauses.append("COALESCE(LTRIM(RTRIM(a.Custom6)), '') = ''")
        elif status == "sent":
            clauses.append("a.Custom6 = ?")
            parameters.append(self.settings.file_status_sent_value)
        elif status == "failed":
            clauses.append("a.Custom6 = ?")
            parameters.append(self.settings.file_status_failed_value)
        return " AND ".join(clauses) or "1 = 1", parameters

    def list_file_formats(self, project_id: str, catalog_id: str) -> list[str]:
        rows = self._fetch_all(
            f"""SELECT DISTINCT {self.FILE_FORMAT} AS file_format
                FROM dbo.PDM_DesignDocumentInfo AS a
                {self.FORMAT_PATH_APPLY}
                WHERE a.ProjectInfoID = ? AND a.FileID = ?
                ORDER BY file_format""",
            (project_id, catalog_id),
        )
        return [row["file_format"] for row in rows if row["file_format"]]

    def list_files(
        self,
        project_id: str,
        *,
        catalog_id: str | None,
        status: str,
        keyword: str,
        page: int,
        page_size: int,
        file_format: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        where_sql, parameters = self._filters(
            project_id=project_id,
            catalog_id=catalog_id,
            status=status,
            keyword=keyword,
        )
        format_path_apply = ""
        if file_format:
            format_path_apply = self.FORMAT_PATH_APPLY
            where_sql += f" AND ({self.FILE_FORMAT}) = ?"
            parameters.append(file_format)
        offset = (page - 1) * page_size
        rows = self._fetch_all(
            f"""
            WITH page_documents AS (
                SELECT
                    a.ID AS document_id,
                    c.Title AS sort_catalog_title,
                    a.DocumentNo AS sort_document_no,
                    COUNT_BIG(*) OVER () AS total_count
                FROM dbo.PDM_DesignDocumentInfo AS a
                JOIN dbo.PDM_NCDocumentCatalog AS c ON a.FileID = c.ID
                {format_path_apply}
                WHERE {where_sql}
                ORDER BY c.Title, a.DocumentNo, a.ID
                OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
            )
            SELECT {self.FILE_COLUMNS}, page.total_count
            FROM page_documents AS page
            JOIN dbo.PDM_DesignDocumentInfo AS a ON a.ID = page.document_id
            JOIN dbo.PDM_NCDocumentCatalog AS c ON a.FileID = c.ID
            {self.PROJECT_JOIN} {self.VERSION_JOIN} {self.PHYSICAL_APPLY}
            ORDER BY page.sort_catalog_title, page.sort_document_no, page.document_id
            """,
            tuple([*parameters, offset, page_size]),
        )
        total = int(rows[0].pop("total_count") or 0) if rows else 0
        for row in rows[1:]:
            row.pop("total_count", None)
        return rows, total

    def get_file(self, document_id: str) -> dict[str, Any] | None:
        where_sql, parameters = self._filters(document_id=document_id)
        rows = self._fetch_all(
            f"""
            SELECT {self.FILE_COLUMNS}
            {self.FILE_FROM}
            WHERE {where_sql}
            """,
            tuple(parameters),
        )
        return rows[0] if rows else None

    def search_files(self, filters: ConditionGroup, *, page: int, page_size: int, sort=()):
        if not filters.rules:
            raise ConditionError("请至少添加一条检索条件，不允许无条件检索全部文件")
        where_sql, parameters = compile_conditions(filters, fields_for("cutting_files", self.settings))
        prepared_sort = prepare_sort(sort, "cutting_files", self.settings)
        orders = [(sort_expression(field), direction) for field, direction in prepared_sort]
        orders = orders or [("c.Title", "ASC"), ("a.DocumentNo", "ASC")]
        sort_columns = ", ".join(f"{expression} AS sort_{i}" for i, (expression, _) in enumerate(orders))
        order_sql = ", ".join(f"{expression} {direction}" for expression, direction in orders) + ", a.ID ASC"
        page_order_sql = ", ".join(f"page.sort_{i} {direction}" for i, (_, direction) in enumerate(orders)) + ", page.document_id ASC"
        source = self._search_from(where_sql)
        # A new search (page 1) always recounts. Pagination shares a short-lived
        # count; it never trusts a total supplied by the browser.
        total = self._search_count(source, where_sql, tuple(parameters), refresh=page == 1)
        page_source = self._search_from(where_sql + " " + order_sql)
        # First select only this page's document IDs, then hydrate its display
        # columns and physical files. Physical-field filters retain the same
        # TOP (1), version matching and AND/OR semantics as get_file().
        rows = self._fetch_all(
            f"""WITH page_documents AS (
                    SELECT a.ID AS document_id, {sort_columns}
                    {page_source} WHERE {where_sql}
                    ORDER BY {order_sql} OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
                )
                SELECT {self.FILE_COLUMNS}
                FROM page_documents AS page
                JOIN dbo.PDM_DesignDocumentInfo AS a ON a.ID = page.document_id
                JOIN dbo.PDM_NCDocumentCatalog AS c ON a.FileID = c.ID
                {self.PROJECT_JOIN} {self.VERSION_JOIN} {self.PHYSICAL_APPLY}
                ORDER BY {page_order_sql}""",
            tuple([*parameters, (page - 1) * page_size, page_size]),
        )
        return rows, int(total or 0)


class MockPdmRepository:
    mode = "mock"

    def __init__(self) -> None:
        self.projects = [
            {
                "project_id": "3E97B5EF-0E12-49E2-87E5-B9440C416022",
                "ship_no": "CMYZ0177",
                "project_name": "扬州切割联调项目",
                "state": "生效",
            },
            {
                "project_id": "PRJ-MOCK-002",
                "ship_no": "CMYZ0188",
                "project_name": "文件派发模拟项目",
                "state": "规划",
            },
        ]
        self.catalogs = [
            {
                "catalog_id": "CAT-ROOT",
                "project_id": self.projects[0]["project_id"],
                "parent_id": None,
                "catalog_type": 1,
                "title": "船体专业",
                "sort_sn": 1,
            },
            {
                "catalog_id": "CAT-SEGMENT",
                "project_id": self.projects[0]["project_id"],
                "parent_id": "CAT-ROOT",
                "catalog_type": 1,
                "title": "PK-707C1",
                "sort_sn": 1,
            },
            {
                "catalog_id": "CAT-GEN",
                "project_id": self.projects[0]["project_id"],
                "parent_id": "CAT-SEGMENT",
                "catalog_type": 2,
                "title": "GEN切割文件",
                "sort_sn": 1,
            },
            {
                "catalog_id": "CAT-MOCK-2",
                "project_id": self.projects[1]["project_id"],
                "parent_id": None,
                "catalog_type": 2,
                "title": "模拟文件组",
                "sort_sn": 1,
            },
        ]
        self.files = [
            {
                "document_id": "F1A0796D-7118-4E37-8F69-B6D917BD6456",
                "project_id": self.projects[0]["project_id"],
                "catalog_id": "CAT-GEN",
                "catalog_title": "GEN切割文件",
                "version_id": "VER-MOCK-001",
                "version": "V1.0",
                "document_no": "f7e50f62-d508-430e-8309-8bf309568095.GEN",
                "pbs_info": "PK-707C1",
                "operator": "模拟操作员",
                "operator_job_no": "MOCK001",
                "operate_time": "2026-08-25T10:30:00",
                "operation_type": "上传",
                "custom6": "",
                "physical_version_no": 1,
                "file_path": "CMYZ0177\\PK-707C1\\f7e50f62-d508-430e-8309-8bf309568095.GEN",
            },
            {
                "document_id": "DOC-MOCK-SENT",
                "project_id": self.projects[0]["project_id"],
                "catalog_id": "CAT-GEN",
                "catalog_title": "GEN切割文件",
                "version_id": "VER-MOCK-002",
                "version": "V2.0",
                "document_no": "completed-sample.GEN",
                "pbs_info": "PK-707C1",
                "operator": "模拟操作员",
                "operator_job_no": "MOCK001",
                "operate_time": "2026-08-25T11:00:00",
                "operation_type": "上传",
                "custom6": "已派发",
                "physical_version_no": 2,
                "file_path": "CMYZ0177\\PK-707C1\\completed-sample.GEN",
            },
            {
                "document_id": "DOC-MOCK-FAILED",
                "project_id": self.projects[1]["project_id"],
                "catalog_id": "CAT-MOCK-2",
                "catalog_title": "模拟文件组",
                "version_id": "VER-MOCK-003",
                "version": "V1.0",
                "document_no": "failed-sample.GEN",
                "pbs_info": "MOCK",
                "operator": "模拟操作员",
                "operator_job_no": "MOCK001",
                "operate_time": "2026-08-25T12:00:00",
                "operation_type": "上传",
                "custom6": "派发失败",
                "physical_version_no": 1,
                "file_path": "CMYZ0188\\MOCK\\failed-sample.GEN",
            },
        ]
        catalogs = {item["catalog_id"]: item for item in self.catalogs}
        for item in self.files:
            catalog = catalogs[item["catalog_id"]]
            item.update(
                {
                    "catalog_parent_id": catalog.get("parent_id"),
                    "catalog_type": catalog.get("catalog_type"),
                    "classification_type": "NC",
                    "document_cname": item["document_no"],
                    "document_ename": None,
                    "document_state": "生效",
                    "downloaded_by": None,
                    "downloaded_by_job_no": None,
                    "downloaded_at": None,
                    "downloaded_version": None,
                    "physical_file_id": "PHY-" + item["document_id"],
                    "physical_version_id": item["version_id"],
                    "physical_file_type": "GEN",
                    "physical_file_name": item["file_path"].replace("\\", "/").rsplit("/", 1)[-1],
                    "physical_file_date": item["operate_time"],
                    "physical_file_operator": item["operator"],
                    "physical_file_operator_job_no": item["operator_job_no"],
                    "physical_page_size": None,
                    "physical_version_code": item["version"],
                    "physical_file_count": 1,
                }
            )

    def list_projects(self, keyword: str = "", limit: int = 100) -> list[dict[str, Any]]:
        cleaned = keyword.strip().lower()
        items = [
            item
            for item in self.projects
            if not cleaned
            or cleaned in str(item["ship_no"]).lower()
            or cleaned in str(item["project_name"]).lower()
        ]
        return items[:limit]

    def list_catalogs(self, project_id: str) -> list[dict[str, Any]]:
        return [item for item in self.catalogs if item["project_id"] == project_id]

    @staticmethod
    def _file_format(item: dict[str, Any]) -> str:
        return (file_suffix(item.get("document_no")) or file_suffix(item.get("file_path"))).lower()

    def list_file_formats(self, project_id: str, catalog_id: str) -> list[str]:
        return sorted({
            file_format
            for item in self.files
            if item["project_id"] == project_id and item["catalog_id"] == catalog_id
            if (file_format := self._file_format(item))
        })

    def list_files(
        self,
        project_id: str,
        *,
        catalog_id: str | None,
        status: str,
        keyword: str,
        page: int,
        page_size: int,
        file_format: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        cleaned = keyword.strip().lower()

        def matches(item: dict[str, Any]) -> bool:
            state = "pending" if not item["custom6"] else "failed" if item["custom6"] == "派发失败" else "sent"
            return (
                item["project_id"] == project_id
                and (not catalog_id or item["catalog_id"] == catalog_id)
                and (status == "all" or state == status)
                and (not file_format or self._file_format(item) == file_format)
                and (
                    not cleaned
                    or cleaned in str(item["document_no"]).lower()
                    or cleaned in str(item["pbs_info"]).lower()
                    or cleaned in str(item["catalog_title"]).lower()
                )
            )

        items = [item for item in self.files if matches(item)]
        offset = (page - 1) * page_size
        return items[offset : offset + page_size], len(items)

    def get_file(self, document_id: str) -> dict[str, Any] | None:
        item = next((item for item in self.files if item["document_id"] == document_id), None)
        if item is None:
            return None
        project = next((project for project in self.projects if project["project_id"] == item["project_id"]), {})
        return {**item, "project_name": project.get("project_name"), "ship_no": project.get("ship_no")}

    def search_files(self, filters: ConditionGroup, *, page: int, page_size: int, sort=()):
        if not filters.rules:
            raise ConditionError("请至少添加一条检索条件，不允许无条件检索全部文件")
        fields = fields_for("cutting_files")
        prepare(filters, fields)
        projects = {item["project_id"]: item for item in self.projects}
        rows = []
        for item in self.files:
            project = projects.get(item["project_id"], {})
            row = {**item, "project_name": project.get("project_name"), "ship_no": project.get("ship_no")}
            if matches_conditions(row, filters, fields):
                rows.append(row)
        prepared_sort = prepare_sort(sort, "cutting_files")
        if prepared_sort:
            rows.sort(key=lambda row: row["document_id"])
            sort_mock_rows(rows, prepared_sort)
        else:
            rows.sort(key=lambda row: (row.get("catalog_title") or "", row.get("document_no") or "", row["document_id"]))
        offset = (page - 1) * page_size
        return rows[offset:offset + page_size], len(rows)
