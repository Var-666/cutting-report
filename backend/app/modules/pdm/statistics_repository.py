"""Read-only PDM statistics, separate from NC instruction browsing."""
from datetime import timedelta
from typing import Any

from app.core.sql_capacity import sql_identity
from app.database.sqlserver import SqlServerClient
from app.models.pdm_statistics import PDM_TYPES, PdmBranchFilters, PdmStatisticsQuery


class PdmStatisticsRepository:
    PLAN_VALUE = "NULLIF(LTRIM(RTRIM(CONVERT(nvarchar(100), d.ArchivedTargetDate, 126))), N'')"
    ACTUAL_VALUE = "NULLIF(LTRIM(RTRIM(CONVERT(nvarchar(100), d.ArchivedFeedBackDate, 126))), N'')"
    PLAN_DATE = f'TRY_CONVERT(date, {PLAN_VALUE})'
    ACTUAL_DATE = f'TRY_CONVERT(date, {ACTUAL_VALUE})'
    DOCUMENT_FROM = '''
        FROM dbo.PDM_DesignDocumentInfo AS d
        JOIN dbo.PDM_DocumentType AS t ON d.DocumentTypeID = t.ID
        LEFT JOIN dbo.BasicConfig_ProjectInfo AS p ON d.ProjectInfoID = p.ID
    '''
    FROM = DOCUMENT_FROM + '''
        LEFT JOIN dbo.PDM_DesignProfessional AS f ON d.DesignProfessionalID = f.ID
    '''
    PROJECT_NAME_FILTER = "COALESCE(p.ProjectInfoName, N'') NOT LIKE N'%待定%'"
    PROJECT_OPTIONS = f'''SELECT N'projects' AS field, CONVERT(nvarchar(200), p.ID) AS value,
        CONVERT(nvarchar(1000), p.ProjectInfoName)
            + CASE WHEN NULLIF(p.ShipNo, N'') IS NULL THEN N'' ELSE N' · ' + p.ShipNo END AS label
        FROM dbo.BasicConfig_ProjectInfo AS p
        WHERE p.ID IS NOT NULL AND NULLIF(LTRIM(RTRIM(CONVERT(nvarchar(1000), p.ProjectInfoName))), N'') IS NOT NULL
            AND {PROJECT_NAME_FILTER}'''

    def __init__(self, client: SqlServerClient) -> None:
        self.client = client

    def _fetch(self, sql: str, parameters: list[Any]) -> list[dict[str, Any]]:
        with sql_identity(None):
            return self.client.fetch_all(sql, tuple(parameters))

    @staticmethod
    def _in(expression: str, values: list[str], parameters: list[Any]) -> str:
        parameters.extend(values)
        return f"{expression} IN ({','.join('?' for _ in values)})" if values else '1=0'

    def _document_scope(self, kind: str, filters: PdmBranchFilters, parameters: list[Any]) -> str:
        clauses = []
        for label, (code, name, _) in PDM_TYPES[kind].items():
            if not filters.types or label in filters.types:
                clauses.append('(t.DesignDocType = ? AND t.Name = ?)')
                parameters.extend([code, name])
        return f"d.ISAbandoned = 0 AND {self.PROJECT_NAME_FILTER} AND ({' OR '.join(clauses)})"

    @staticmethod
    def fields(kind: str) -> dict[str, str]:
        return {
            'projects': "COALESCE(CONVERT(nvarchar(200), d.ProjectInfoID), N'')",
            'professions': "COALESCE(CONVERT(nvarchar(200), d.DesignProfessionalID), N'')",
            'responsible_people': "COALESCE(CONVERT(nvarchar(200), d.ResponsiblePerson), N'')",
            **({
                'levels': "COALESCE(CONVERT(nvarchar(200), d.Custom12), N'')",
                'areas': "COALESCE(CONVERT(nvarchar(200), d.Custom11), N'')",
                # Historical PDM rows mix boolean text and Chinese labels; blanks are unspecified.
                'manufactory': """CASE UPPER(LTRIM(RTRIM(CONVERT(nvarchar(200), d.Custom14))))
                    WHEN N'TRUE' THEN N'是' WHEN N'是' THEN N'是'
                    WHEN N'FALSE' THEN N'否' WHEN N'否' THEN N'否'
                    ELSE COALESCE(CONVERT(nvarchar(200), d.Custom14), N'') END""",
            } if kind == 'equipment' else {
                'batches': "COALESCE(CONVERT(nvarchar(200), d.Custom14), N'')",
                'areas': "COALESCE(CONVERT(nvarchar(200), d.Custom16), N'')",
                'classifications': "COALESCE(CONVERT(nvarchar(200), d.Custom17), N'')",
                'weights': "COALESCE(CONVERT(nvarchar(200), d.Custom7), N'')",
            }),
        }

    def options(self, kind: str, filters: PdmBranchFilters) -> list[dict[str, Any]]:
        parameters: list[Any] = []
        where = self._document_scope(kind, filters, parameters)
        fields = self.fields(kind)
        profession_label = "COALESCE(NULLIF(CONVERT(nvarchar(1000), f.Name), N''), N'未填写')"
        values = ','.join(f"(N'{key}', {expression}, {profession_label if key == 'professions' else expression})"
                          for key, expression in fields.items() if key != 'projects')
        if filters.projects:
            where += ' AND ' + self._in(fields['projects'], filters.projects, parameters)
        if filters.professions:
            where += " AND (v.field = N'professions' OR " + self._in(fields['professions'], filters.professions, parameters) + ')'
        return self._fetch(f'''SELECT DISTINCT v.field, v.value, v.label
            {self.FROM} CROSS APPLY (VALUES {values}) AS v(field, value, label)
            WHERE {where}
            UNION ALL
            {self.PROJECT_OPTIONS}
            ORDER BY field, label, value''', parameters)

    def option_records(self, kind: str) -> list[dict[str, Any]]:
        parameters: list[Any] = []
        where = self._document_scope(kind, PdmBranchFilters(), parameters)
        fields = ', '.join(f'{expression} AS {name}' for name, expression in self.fields(kind).items())
        return self._fetch(f'''SELECT DISTINCT t.Name AS type_name,
            COALESCE(NULLIF(CONVERT(nvarchar(1000), f.Name), N''), N'未填写') AS profession_label,
            {fields}
            {self.FROM} WHERE {where}''', parameters)

    def project_options(self) -> list[dict[str, Any]]:
        return self._fetch(self.PROJECT_OPTIONS + ' ORDER BY label, value', [])

    def summary(self, kind: str, filters: PdmBranchFilters, query: PdmStatisticsQuery) -> list[dict[str, Any]]:
        parameters: list[Any] = [query.end_date, query.end_date]
        # A blank selected date falls back to the other date; two blanks belong to every interval.
        primary, primary_value, fallback = ((self.ACTUAL_DATE, self.ACTUAL_VALUE, self.PLAN_DATE)
                                            if query.date_basis == 'actual'
                                            else (self.PLAN_DATE, self.PLAN_VALUE, self.ACTUAL_DATE))
        population = f'''(
            ({primary} >= ? AND {primary} < ?)
            OR ({primary_value} IS NULL AND {fallback} >= ? AND {fallback} < ?)
            OR ({self.PLAN_VALUE} IS NULL AND {self.ACTUAL_VALUE} IS NULL)
        )'''
        end_exclusive = query.end_date + timedelta(days=1)
        parameters.extend([query.start_date, end_exclusive, query.start_date, end_exclusive])
        fields = self.fields(kind)
        selections = {
            'responsible_people': filters.responsible_people,
            'levels': filters.levels,
            'areas': filters.areas,
            'manufactory': filters.manufactory,
            'batches': filters.batches,
            'classifications': filters.classifications,
            'weights': filters.weights,
        }
        for key, expression in fields.items():
            if key in ('projects', 'professions'):
                continue
            values = selections[key]
            if values or (key == 'responsible_people' and values is not None):
                population += ' AND ' + self._in(expression, values, parameters)
        scope = self._document_scope(kind, filters, parameters)
        for key, values in (('projects', filters.projects), ('professions', filters.professions)):
            if values:
                scope += ' AND ' + self._in(fields[key], values, parameters)
        # One read retains all candidate groups, including groups with zero in-period documents.
        return self._fetch(f'''SELECT j.type_name, j.project_id, j.project_name, j.ship_no,
            j.profession_id, j.profession_name,
            COUNT_BIG(CASE WHEN j.in_population = 1 THEN 1 END) AS total,
            SUM(CONVERT(bigint, CASE WHEN j.in_population = 1 AND j.actual_date <= ? THEN 1 ELSE 0 END)) AS completed,
            SUM(CONVERT(bigint, CASE WHEN j.in_population = 1 AND j.actual_date <= ?
                AND (j.plan_value IS NULL OR j.actual_date <= j.plan_date) THEN 1 ELSE 0 END)) AS on_time
            FROM (
                SELECT t.Name AS type_name,
                    CONVERT(nvarchar(200), d.ProjectInfoID) AS project_id,
                    COALESCE(p.ProjectInfoName, N'未填写') AS project_name,
                    COALESCE(p.ShipNo, N'') AS ship_no,
                    CONVERT(nvarchar(200), d.DesignProfessionalID) AS profession_id,
                    COALESCE(f.Name, N'未填写') AS profession_name,
                    {self.PLAN_VALUE} AS plan_value, {self.PLAN_DATE} AS plan_date,
                    {self.ACTUAL_DATE} AS actual_date,
                    CASE WHEN {population} THEN 1 ELSE 0 END AS in_population
                {self.FROM} WHERE {scope}
            ) j
            GROUP BY j.type_name, j.project_id, j.project_name, j.ship_no, j.profession_id, j.profession_name
            ORDER BY j.type_name, j.project_name, j.profession_name''', parameters)

    def overview(self, kind: str) -> list[dict[str, Any]]:
        parameters: list[Any] = []
        where = self._document_scope(kind, PdmBranchFilters(), parameters)
        return self._fetch(f'''SELECT COUNT_BIG(*) AS total,
            COALESCE(SUM(CONVERT(bigint, CASE WHEN {self.ACTUAL_DATE} IS NOT NULL THEN 1 ELSE 0 END)), 0) AS completed,
            COALESCE(SUM(CONVERT(bigint, CASE WHEN {self.ACTUAL_DATE} IS NOT NULL
                AND ({self.PLAN_VALUE} IS NULL OR {self.ACTUAL_DATE} <= {self.PLAN_DATE})
                THEN 1 ELSE 0 END)), 0) AS on_time
            {self.DOCUMENT_FROM}
            WHERE {where}''', parameters)
