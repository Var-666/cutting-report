"""Read-only welding queries; business SQL stays separate from MySQL connections."""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Literal

from app.modules.welding.models import WeldingQuery
from app.database.mysql import MySqlClient, MySqlSession

JobBreakdown = Literal['speeds', 'jobs', 'workpieces']
TimeBounds = tuple[str, str]

TABLES = ('weld_info_table', 'weld_part_info_table', 'welding_seam_info_table')


def aggregate_sort_key(row: dict, keys: tuple[str, ...]) -> tuple:
    # MySQL ASC puts NULL before values, including the valid identifier 0.
    return tuple((row.get(key) is not None, row.get(key) or 0) for key in keys)


def valid_serial(column: str) -> str:
    return f"({column} IS NOT NULL AND TRIM({column}) <> '' AND LOWER(TRIM({column})) NOT IN ('unknown', 'null'))"


def valid_time(column: str) -> str:
    pattern = r'^[1-9][0-9]{3}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]) ([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$'
    shape = f"(CHAR_LENGTH({column}) = 19 AND {column} REGEXP '{pattern}')"
    # Only a validated year/month reaches DATE conversion, including on strict MySQL servers.
    month = f"CONCAT(LEFT({column}, 7), '-01')"
    return f"(CASE WHEN {shape} THEN CAST(SUBSTRING({column}, 9, 2) AS UNSIGNED) <= DAY(LAST_DAY({month})) ELSE 0 END)"


JOB_FIELDS = 'id, serial_number, device_no, robot_no, riser_no, welding_seam_no, weld_task_serial_number, weld_type, weld_speed, weld_lenght, wrap_angle_lenght, used_time, start_time, end_time, state, update_date'
JOB_IDENTITY = 'serial_number, end_time, weld_type, weld_lenght, used_time'
PART_FIELDS = 'id, serial_number, project_no, project_name, section_no, part_no, device_no, theory_lenght, reality_lenght, weld_rate, arc_rate, used_time, weld_used_time, start_time, end_time, state, update_date'
SEAM_FIELDS = 'id, serial_number, device_no, robot_no, riser_no, welding_seam_no, theory_lenght, reality_lenght, used_time, start_time, end_time, state, update_date'
CLOSING_JOB_METRICS = ('job_count', 'weld_length_m', 'working_hours')
MONTHLY_JOB_METRICS = (*CLOSING_JOB_METRICS, 'involved_part_count')


def device_scope(column: str, device_nos: tuple[int, ...]) -> str:
    return f" AND {column} IN ({','.join('%s' for _ in device_nos)})" if device_nos else ""


def part_select_fields(alias: str, project_name: str | None = None) -> str:
    return ', '.join(
        f'{project_name} AS project_name' if field == 'project_name' and project_name else f'{alias}.{field}'
        for field in PART_FIELDS.split(', ')
    )


PROJECT_ASSIGNMENT = """CASE WHEN o.owner_count = 1 THEN o.project_no END AS project_no,
    CASE WHEN o.owner_count = 1 AND o.project_no IS NOT NULL THEN o.project_name END AS project_name,
    CASE WHEN o.owner_count > 1 THEN 'ambiguous'
         WHEN o.project_no IS NOT NULL THEN 'linked' ELSE 'unassigned' END AS project_status"""


def project_owners(device_nos: tuple[int, ...]) -> str:
    return f'''SELECT owners.serial_number, owners.owner_count, owners.project_no, names.project_name
        FROM (
            SELECT p.serial_number, COUNT(*) AS owner_count,
                MIN(NULLIF(TRIM(p.project_no), '')) AS project_no
            FROM weld_part_info_table p JOIN involved i ON i.serial_number = p.serial_number
            WHERE 1=1{device_scope('p.device_no', device_nos)} GROUP BY p.serial_number
        ) owners
        LEFT JOIN (
            SELECT NULLIF(TRIM(p.project_no), '') AS project_no,
                MIN(NULLIF(TRIM(p.project_name), '')) AS project_name
            FROM weld_part_info_table p
            WHERE NULLIF(TRIM(p.project_no), '') IS NOT NULL
            GROUP BY NULLIF(TRIM(p.project_no), '')
        ) names ON names.project_no = owners.project_no'''


def workpiece_project_allocations(device_nos: tuple[int, ...], query: WeldingQuery) -> tuple[str, tuple]:
    """Expand ambiguous serials into project rows without duplicating job metrics."""
    filters: list[str] = []
    values: list[Any] = []
    for name, value in (('project_no', query.project_no), ('section_no', query.section_no), ('part_no', query.part_no)):
        if value:
            filters.append(f'p.{name} = %s')
            values.append(value)
    if query.part_state is not None:
        filters.append('p.state = %s')
        values.append(query.part_state)
    predicate = f" AND {' AND '.join(filters)}" if filters else ''
    return f''', project_rows_raw AS (
                SELECT p.serial_number, NULLIF(TRIM(p.project_no), '') AS project_no,
                    MIN(NULLIF(TRIM(p.project_name), '')) AS project_name,
                    SUM(CASE WHEN p.weld_used_time > 0 THEN p.weld_used_time ELSE 0 END) AS allocation_weight
                FROM weld_part_info_table p JOIN involved i ON i.serial_number = p.serial_number
                WHERE 1=1{device_scope('p.device_no', device_nos)}{predicate}
                GROUP BY p.serial_number, NULLIF(TRIM(p.project_no), '')
            ), project_names AS (
                SELECT project_no, MIN(project_name) AS project_name
                FROM project_rows_raw
                WHERE project_no IS NOT NULL
                GROUP BY project_no
            ), project_rows AS (
                SELECT raw.serial_number, raw.project_no, names.project_name, raw.allocation_weight
                FROM project_rows_raw raw JOIN project_names names ON names.project_no = raw.project_no
            ), project_candidates AS (
                SELECT serial_number, project_no, project_name, allocation_weight
                FROM project_rows WHERE project_no IS NOT NULL
                UNION ALL
                SELECT i.serial_number, NULL, NULL, 0
                FROM involved i
                WHERE NOT EXISTS (
                    SELECT 1 FROM project_rows p
                    WHERE p.serial_number = i.serial_number AND p.project_no IS NOT NULL
                )
            ), project_ranked AS (
                SELECT c.*, COUNT(*) OVER (PARTITION BY c.serial_number) AS project_count,
                    SUM(c.allocation_weight) OVER (PARTITION BY c.serial_number) AS total_weight,
                    ROW_NUMBER() OVER (
                        PARTITION BY c.serial_number
                        ORDER BY c.project_no IS NULL, c.project_no
                    ) AS project_rank
                FROM project_candidates c
            ), project_allocations AS (
                SELECT serial_number, project_no, project_name, project_rank,
                    CASE WHEN project_count = 1 THEN 1.0
                         WHEN total_weight > 0 THEN allocation_weight / total_weight
                         ELSE 1.0 / project_count END AS allocation_ratio
                FROM project_ranked
            )''', (*device_nos, *values)


def job_conditions(query: WeldingQuery, alias: str = 'j', device_nos: tuple[int, ...] = (), *,
                   windows: tuple[TimeBounds, ...] = (), workpiece_serials: tuple[str, ...] = ()) -> tuple[str, tuple]:
    windows = windows or (query.bounds,)
    condition = f'({alias}.end_time >= %s AND {alias}.end_time < %s)'
    clauses = ['(' + ' OR '.join(condition for _ in windows) + ')']
    values: list[Any] = [value for span in windows for value in span]
    if device_nos:
        clauses.append(f"{alias}.device_no IN ({','.join('%s' for _ in device_nos)})")
        values.extend(device_nos)
    for name, value in (('device_no', query.device_no), ('robot_no', query.robot_no),
                        ('weld_type', query.weld_type), ('serial_number', query.serial_number)):
        if value is not None and value != '':
            clauses.append(f'{alias}.{name} = %s')
            values.append(value)
    if workpiece_serials:
        placeholders = ','.join('%s' for _ in workpiece_serials)
        clauses.append(f'{alias}.serial_number IN ({placeholders})')
        values.extend(workpiece_serials)
    if query.state is not None:
        clauses.append(f'{alias}.state = %s')
        values.append(query.state)
    if any((query.project_no, query.section_no, query.part_no)) or query.part_state is not None:
        linked = [f'p.serial_number = {alias}.serial_number', valid_serial('p.serial_number') + device_scope('p.device_no', device_nos)]
        values.extend(device_nos)
        for name, value in (('project_no', query.project_no), ('section_no', query.section_no), ('part_no', query.part_no)):
            if value:
                linked.append(f'p.{name} = %s')
                values.append(value)
        if query.part_state is not None:
            linked.append('p.state = %s')
            values.append(query.part_state)
        clauses.append(f"EXISTS (SELECT 1 FROM weld_part_info_table p WHERE {' AND '.join(linked)})")
    if query.anomalies_only:
        clauses.append(f'({alias}.weld_lenght IS NULL OR {alias}.weld_lenght <= 0 OR {alias}.used_time IS NULL OR {alias}.used_time <= 0 OR NOT COALESCE({valid_serial(f"{alias}.serial_number")}, 0) OR NOT COALESCE({valid_time(f"{alias}.end_time")}, 0))')
    return ' AND '.join(clauses), tuple(values)


def job_source(query: WeldingQuery, device_nos: tuple[int, ...] = (), *,
               bounds: tuple[str, str] | None = None) -> tuple[str, tuple]:
    sql, values = job_rows(query, device_nos=device_nos, windows=(bounds,) if bounds else ())
    return f'({sql}) j', values


def job_rows(query: WeldingQuery, alias: str = 'j', device_nos: tuple[int, ...] = (), *,
             windows: tuple[TimeBounds, ...] = (), workpiece_serials: tuple[str, ...] = (),
             group_stations: bool = False, details: bool = False) -> tuple[str, tuple]:
    scope = query.model_copy(update={'device_no': None, 'robot_no': None})
    where, values = job_conditions(scope, alias, device_nos, windows=windows, workpiece_serials=workpiece_serials)
    station_filters = [(key, value) for key, value in (('device_no', query.device_no), ('robot_no', query.robot_no)) if value is not None]
    match = ' AND '.join(f'{key} = %s' for key, _ in station_filters)
    match_field = f', MAX(CASE WHEN {match} THEN 1 ELSE 0 END) OVER task_window AS matches_station' if match else ''
    identity = f'{JOB_IDENTITY}, CASE WHEN valid_end_time AND valid_serial_number THEN NULL ELSE id END'
    # Only equipment statistics need to resolve a single station for a shared job.
    # Monthly, project and detail reads still match any participating device/robot.
    station_fields = ''
    if group_stations:
        single_device = ('(COUNT(device_no) OVER task_window = 0 OR (COUNT(device_no) OVER task_window = COUNT(*) OVER task_window'
                         ' AND MIN(device_no) OVER task_window = MAX(device_no) OVER task_window))')
        single_robot = 'COUNT(robot_no) OVER task_window = COUNT(*) OVER task_window AND MIN(robot_no) OVER task_window = MAX(robot_no) OVER task_window'
        station_fields = f""", CASE WHEN {single_device} THEN device_no END AS group_device_no,
            CASE WHEN {single_device} AND {single_robot} THEN robot_no END AS group_robot_no"""
    fields = JOB_FIELDS if details else f'id, device_no, robot_no, weld_speed, {JOB_IDENTITY}'
    # A window already materializes the shared task CTE. Only station filters need
    # a second layer, since they apply to the participants after deduplication.
    sql = f'''SELECT source_rows.*, MIN(id) OVER task_window AS task_id{station_fields}{match_field}
        FROM (
            SELECT {fields}, {valid_time(f"{alias}.end_time")} AS valid_end_time,
                {valid_serial(f"{alias}.serial_number")} AS valid_serial_number
            FROM weld_info_table {alias} WHERE {where} LIMIT 18446744073709551615
        ) source_rows
        WINDOW task_window AS (PARTITION BY {identity})'''
    if not match:
        return sql, values
    return f'SELECT * FROM ({sql}) tasks WHERE matches_station = 1 LIMIT 18446744073709551615', (
        *(value for _, value in station_filters), *values)


def job_aggregates(alias: str = 'j') -> dict[str, str]:
    anchor = f'{alias}.id = {alias}.task_id'
    time = f'({anchor} AND {alias}.valid_end_time)'
    length = f'({time} AND {alias}.weld_lenght > 0)'
    duration = f'({time} AND {alias}.used_time > 0)'
    paired = f'({length} AND {alias}.used_time > 0)'
    serial = f'{alias}.valid_serial_number'
    columns = {
        'source_rows': f'COALESCE(SUM({anchor}), 0)', 'job_count': f'COALESCE(SUM({time}), 0)',
        'involved_part_count': f'COUNT(DISTINCT CASE WHEN {time} AND {serial} THEN {alias}.serial_number END)',
        'weld_length_m': f'COALESCE(SUM(CASE WHEN {length} THEN {alias}.weld_lenght ELSE 0 END), 0) / 1000',
        'working_hours': f'COALESCE(SUM(CASE WHEN {duration} THEN {alias}.used_time ELSE 0 END), 0) / 3600',
        'output_per_hour': f'SUM(CASE WHEN {paired} THEN {alias}.weld_lenght ELSE 0 END) / 1000 / NULLIF(SUM(CASE WHEN {paired} THEN {alias}.used_time ELSE 0 END) / 3600, 0)',
        'device_count': f'COUNT(DISTINCT CASE WHEN {alias}.valid_end_time THEN {alias}.device_no END)',
        'robot_station_count': f'COUNT(DISTINCT CASE WHEN {alias}.valid_end_time THEN {alias}.device_no END, CASE WHEN {alias}.valid_end_time THEN {alias}.robot_no END)',
        'invalid_time_rows': f'COALESCE(SUM({anchor} AND NOT COALESCE({alias}.valid_end_time, 0)), 0)',
        'invalid_serial_rows': f'COALESCE(SUM({anchor} AND NOT COALESCE({serial}, 0)), 0)',
        'invalid_length_rows': f'COALESCE(SUM({anchor} AND ({alias}.weld_lenght IS NULL OR {alias}.weld_lenght <= 0)), 0)',
        'invalid_duration_rows': f'COALESCE(SUM({anchor} AND ({alias}.used_time IS NULL OR {alias}.used_time <= 0)), 0)',
        'unverified_state_rows': f'COALESCE(SUM({anchor}), 0)',
    }
    for code, name in ((0, 'flat_wrap_length_m'), (1, 'flat_length_m'), (2, 'vertical_wrap_length_m'), (3, 'vertical_length_m')):
        columns[name] = f'COALESCE(SUM(CASE WHEN {length} AND {alias}.weld_type = {code} THEN {alias}.weld_lenght ELSE 0 END), 0) / 1000'
    columns['unknown_length_m'] = f'COALESCE(SUM(CASE WHEN {length} AND ({alias}.weld_type IS NULL OR {alias}.weld_type NOT IN (0,1,2,3)) THEN {alias}.weld_lenght ELSE 0 END), 0) / 1000'
    return columns


def job_aggregate(alias: str = 'j') -> str:
    return ', '.join(f'{expression} AS {name}' for name, expression in job_aggregates(alias).items())


class WeldingRepository:
    def __init__(self, client: MySqlClient, *, device_nos: tuple[int, ...] = ()) -> None:
        self.client = client
        self.device_nos = device_nos

    def summary(self, session: MySqlSession, query: WeldingQuery, *,
                bounds: tuple[str, str] | None = None) -> dict:
        source, values = job_source(query, self.device_nos, bounds=bounds)
        return session.fetch(f'SELECT {job_aggregate()} FROM {source}', values, limit=1)[0]

    def window_totals(self, session: MySqlSession, query: WeldingQuery,
                      windows: tuple[TimeBounds, ...]) -> dict[TimeBounds, dict]:
        # End time is part of the deduplication key, so overlapping windows may
        # share one task set without losing distinct workpiece counts per window.
        source, values = job_rows(query, device_nos=self.device_nos, windows=windows)
        expressions = job_aggregates()
        metrics = ', '.join(f'{expressions[key]} AS {key}' for key in MONTHLY_JOB_METRICS)
        branches = ' UNION ALL '.join(
            f"""SELECT {index} AS span_id, {metrics} FROM scoped_jobs j
                WHERE j.end_time >= %s AND j.end_time < %s""" for index in range(len(windows)))
        times = tuple(value for span in windows for value in span)
        rows = session.fetch(f'WITH scoped_jobs AS ({source}) {branches}', (*values, *times), limit=len(windows))
        return {windows[row.pop('span_id')]: row for row in rows}

    def crosses_window_end(self, session: MySqlSession, end: str) -> bool:
        scope = device_scope('device_no', self.device_nos)
        return bool(session.fetch(
            f"""SELECT 1 FROM weld_info_table WHERE start_time < %s
                AND (end_time >= %s OR end_time IS NULL OR end_time = ''){scope} LIMIT 1""",
            (end, end, *self.device_nos), limit=1,
        ))

    def daily_power(self, session: MySqlSession, selected: date, device_no: int | None) -> dict[int, dict[str, str | None]]:
        devices = self.device_nos
        if device_no is not None:
            if devices and device_no not in devices:
                return {}
            devices = (device_no,)
        day = f'{selected.year}.{selected.month}.{selected.day}'
        scope = device_scope("SUBSTRING_INDEX(para_station, '-', 1)", devices)
        rows = session.fetch(f'''SELECT para_station, para_name, para_0
            FROM xirobot.common_para_table_production_data_magnet_server
            WHERE ((para_name = 'dTime' AND para_station LIKE %s)
                OR (para_name = 'strUpdateTime' AND para_station LIKE %s)){scope}
            ORDER BY id DESC LIMIT 10001''',
            (f'设备%-{day}-运行时间', f'设备%-{day}-更新时间', *(f'设备{device}' for device in devices)), limit=10001)
        if len(rows) > 10000:
            raise ValueError('当天设备运行记录过多，请选择单台设备查询')
        readings: dict[int, dict[str, str | None]] = {}
        for row in rows:
            prefix, _, suffix = row['para_station'].partition('-')
            station = re.fullmatch(r'设备([0-9]{1,10})', prefix)
            if station is not None and suffix in (f'{day}-运行时间', f'{day}-更新时间'):
                readings.setdefault(int(station[1]), {}).setdefault(row['para_name'], row['para_0'])
        return readings

    def daily_device_welding(self, session: MySqlSession, selected: date, cutoffs: dict[int, str]) -> dict[int, dict]:
        if not cutoffs:
            return {}
        source, values = job_rows(WeldingQuery(start=selected, end=selected), device_nos=tuple(cutoffs))
        device_cutoff = ' '.join('WHEN %s THEN %s' for _ in cutoffs)
        cutoff_params = tuple(value for pair in cutoffs.items() for value in pair)
        rows = session.fetch(f'''SELECT device_no, SUM(CASE WHEN used_time > 0 THEN used_time ELSE 0 END) AS seconds,
                SUM(CASE WHEN used_time IS NULL OR used_time <= 0 THEN 1 ELSE 0 END) AS invalid_durations
            FROM (SELECT DISTINCT j.device_no, j.task_id, j.used_time FROM ({source}) j
                WHERE j.valid_end_time AND j.end_time <= CASE j.device_no {device_cutoff} END) device_jobs
            GROUP BY device_no''', (*values, *cutoff_params), limit=len(cutoffs) + 1)
        return {row['device_no']: row for row in rows}

    @staticmethod
    def _monthly_sql(source: str) -> str:
        expressions = job_aggregates()
        metrics = ', '.join(f'{expressions[key]} AS {key}' for key in MONTHLY_JOB_METRICS)
        return f"""SELECT LEFT(j.end_time, 7) AS production_month, {metrics}
            FROM {source} WHERE j.valid_end_time GROUP BY production_month"""

    def monthly(self, session: MySqlSession, query: WeldingQuery) -> list[dict]:
        source, values = job_source(query, self.device_nos)
        return session.fetch(self._monthly_sql(source), values, limit=13)

    @staticmethod
    def _project_groups(*, daily: bool) -> str:
        day = 'production_date, ' if daily else ''
        waiting = ', NULL AS waiting_time' if daily else ''
        return f"""assigned AS (
                SELECT LEFT(j.end_time, 10) AS production_date, j.serial_number, j.valid_serial_number, j.weld_lenght, j.used_time,
                    {PROJECT_ASSIGNMENT}
                FROM scoped_jobs j LEFT JOIN owners o ON j.valid_serial_number AND o.serial_number = j.serial_number
                WHERE j.valid_end_time AND j.id = j.task_id),
            grouped AS (
                SELECT {day}project_no, MIN(project_name) AS project_name, project_status,
                    COALESCE(SUM(CASE WHEN weld_lenght > 0 THEN weld_lenght ELSE 0 END), 0) / 1000 AS weld_length_m,
                    COUNT(DISTINCT CASE WHEN valid_serial_number THEN serial_number END) AS involved_part_count,
                    COALESCE(SUM(CASE WHEN used_time > 0 THEN used_time ELSE 0 END), 0) / 3600 AS welding_time{waiting}
                FROM assigned GROUP BY {day}project_no, project_status)"""

    def _project_totals_query(self, query: WeldingQuery, *, daily: bool) -> tuple[str, tuple]:
        source, values = job_rows(query, device_nos=self.device_nos)
        return f"""WITH scoped_jobs AS ({source}),
            involved AS (SELECT DISTINCT serial_number FROM scoped_jobs WHERE valid_end_time AND valid_serial_number),
            owners AS ({project_owners(self.device_nos)}),
            {self._project_groups(daily=daily)}""", (*values, *self.device_nos)

    def project_output(self, session: MySqlSession, query: WeldingQuery) -> list[dict]:
        sql, params = self._project_totals_query(query, daily=False)
        return session.fetch(f'{sql} SELECT * FROM grouped ORDER BY weld_length_m DESC, project_no, project_status LIMIT 7',
                             params, limit=7)

    def daily_by_project(self, session: MySqlSession, query: WeldingQuery, *, limit: int | None = None) -> tuple[list[dict], int]:
        sql, params = self._project_totals_query(query, daily=True)
        total = session.fetch(f'{sql} SELECT COUNT(*) AS total FROM grouped', params, limit=1)[0]['total']
        if not total or (limit is not None and total >= limit):
            return [], total
        direction = 'DESC' if query.descending else 'ASC'
        order = f'weld_length_m {direction}, ' if query.sort_by == 'length' else ''
        size, offset = (limit, 0) if limit is not None else (query.page_size, (query.page - 1) * query.page_size)
        rows = session.fetch(f'{sql} SELECT * FROM grouped ORDER BY {order}production_date {direction}, project_no, project_status LIMIT %s OFFSET %s',
                             (*params, size, offset), limit=size)
        return rows, total

    def closing_job_totals(self, session: MySqlSession, query: WeldingQuery, bounds: tuple[str, str]) -> list[dict]:
        source, params = job_rows(query, device_nos=self.device_nos, windows=(bounds,))
        expressions = job_aggregates()
        metrics = ', '.join(f'{expressions[key]} AS {key}' for key in CLOSING_JOB_METRICS)
        return session.fetch(f'''SELECT CONCAT(LEFT(j.end_time, 10),
                CASE WHEN SUBSTRING(j.end_time, 12, 2) >= '17' THEN ' 17:00:00' ELSE ' 00:00:00' END) AS bucket_start, {metrics}
            FROM ({source}) j WHERE j.valid_end_time GROUP BY bucket_start''', params, limit=126)

    @staticmethod
    def _speed_sql(source: str) -> str:
        return f"""SELECT CASE WHEN j.weld_speed IS NULL OR j.weld_speed <= 0 THEN '未记录或无效'
            WHEN j.weld_speed < 300 THEN '<300' WHEN j.weld_speed < 600 THEN '300–599' ELSE '≥600' END AS speed_band,
            COUNT(*) AS job_count FROM {source} WHERE j.valid_end_time AND j.id = j.task_id GROUP BY speed_band"""

    def speed_distribution(self, session: MySqlSession, query: WeldingQuery) -> list[dict]:
        source, values = job_source(query, self.device_nos)
        return session.fetch(self._speed_sql(source) + ' ORDER BY speed_band', values, limit=5)

    def _job_branches(self, query: WeldingQuery, empty_metrics: str, breakdown: JobBreakdown) -> str:
        # The extra tables have different columns. Only serialize the bounded output rows,
        # retaining MySQL's ordering (including collation and the page's id tie-breaker).
        def branch(bucket: str, sql: str, fields: tuple[str, ...], order: str) -> str:
            pairs = ', '.join(f"'{key}', d.{key}" for key in fields)
            return f""" UNION ALL SELECT '{bucket}', NULL, NULL, NULL, {empty_metrics}, NULL, NULL,
                JSON_OBJECT({pairs}), ROW_NUMBER() OVER (ORDER BY {order}) FROM ({sql}) d"""

        result = branch('speeds', self._speed_sql('scoped_jobs j'), ('speed_band', 'job_count'), 'speed_band')
        if breakdown == 'speeds':
            return result
        if breakdown == 'workpieces':
            column = {'time': 'end_time', 'length': 'weld_length_m', 'id': 'id'}[query.sort_by]
            direction = 'DESC' if query.descending else 'ASC'
            order = f'{column} {direction}, id {direction}'
            pieces = f"""SELECT allocated.*, COUNT(*) OVER() AS workpiece_total FROM (
                SELECT weighted.serial_number, weighted.end_time, weighted.id,
                    weighted.project_no, weighted.project_name, weighted.project_status,
                    weighted.source_job_count,
                    weighted.base_job_count
                        + CASE WHEN weighted.project_rank = 1
                               THEN weighted.job_count - weighted.base_job_total ELSE 0 END AS job_count,
                    weighted.base_weld_length_m
                        + CASE WHEN weighted.project_rank = 1
                               THEN weighted.weld_length_m - weighted.base_weld_length_total ELSE 0 END AS weld_length_m,
                    weighted.base_working_hours
                        + CASE WHEN weighted.project_rank = 1
                               THEN weighted.working_hours - weighted.base_working_hours_total ELSE 0 END AS working_hours,
                    weighted.project_rank
                FROM (
                    SELECT j.serial_number, j.end_time, j.id, j.job_count AS source_job_count,
                        j.job_count, j.weld_length_m, j.working_hours,
                        a.project_no, a.project_name,
                        CASE WHEN a.project_no IS NULL THEN 'unassigned' ELSE 'linked' END AS project_status,
                        FLOOR(j.job_count * a.allocation_ratio) AS base_job_count,
                        j.weld_length_m * a.allocation_ratio AS base_weld_length_m,
                        j.working_hours * a.allocation_ratio AS base_working_hours,
                        SUM(FLOOR(j.job_count * a.allocation_ratio)) OVER (PARTITION BY j.serial_number) AS base_job_total,
                        SUM(j.weld_length_m * a.allocation_ratio) OVER (PARTITION BY j.serial_number) AS base_weld_length_total,
                        SUM(j.working_hours * a.allocation_ratio) OVER (PARTITION BY j.serial_number) AS base_working_hours_total,
                        a.project_rank
                    FROM involved j JOIN project_allocations a ON a.serial_number = j.serial_number
                ) weighted
            ) allocated
            ORDER BY allocated.{column} {direction}, allocated.id {direction}, allocated.project_rank ASC
            LIMIT %s OFFSET %s"""
            result += branch('workpieces', pieces, ('serial_number', 'end_time', *CLOSING_JOB_METRICS,
                            'project_no', 'project_name', 'project_status', 'source_job_count', 'workpiece_total'), order)
        project_order = 'weld_length_m DESC, project_no, project_status'
        result += branch('projects', f'SELECT * FROM grouped ORDER BY {project_order} LIMIT 7',
                         ('project_no', 'project_name', 'project_status', 'weld_length_m',
                          'involved_part_count', 'welding_time'), project_order)
        if query.start.replace(day=1) != query.end.replace(day=1):
            result += branch('monthly', self._monthly_sql('scoped_jobs j'),
                             ('production_month', *MONTHLY_JOB_METRICS), 'production_month')
        return result

    def statistics(self, session: MySqlSession, query: WeldingQuery, *,
                   breakdown: JobBreakdown | None = None) -> dict[str, list[dict]]:
        source, values = job_rows(query, 'source_job', self.device_nos, group_stations=True)
        expressions = job_aggregates()
        aggregates = ', '.join(f'{expr} AS {name}' for name, expr in expressions.items())
        empty_metrics = ', '.join(f'NULL AS {name}' for name in expressions)
        # Project ownership and the workpiece page need the same set of unique serials.
        involved = 'SELECT DISTINCT serial_number FROM scoped_jobs WHERE valid_end_time AND valid_serial_number'
        if breakdown == 'workpieces':
            metrics = ', '.join(f'{expressions[key]} AS {key}' for key in CLOSING_JOB_METRICS)
            involved = f"""SELECT j.serial_number, MAX(j.end_time) AS end_time, MAX(j.id) AS id, {metrics}
                FROM scoped_jobs j WHERE j.id = j.task_id AND j.valid_end_time AND j.valid_serial_number
                GROUP BY j.serial_number"""
        include_projects = breakdown in ('jobs', 'workpieces')
        owners = project_owners(self.device_nos) if include_projects else f"""SELECT p.serial_number, COUNT(*) AS owner_count
            FROM weld_part_info_table p JOIN involved i ON i.serial_number = p.serial_number
            WHERE 1=1{device_scope('p.device_no', self.device_nos)} GROUP BY p.serial_number"""
        workpiece_allocations, allocation_values = (
            workpiece_project_allocations(self.device_nos, query) if breakdown == 'workpieces' else ('', ())
        )
        projects = ', ' + self._project_groups(daily=False) if include_projects else ''
        sql = f"""WITH scoped_jobs AS ({source}),
            involved AS ({involved}),
            owners AS ({owners}){workpiece_allocations}{projects}
            SELECT 'summary' AS bucket, NULL AS production_date, NULL AS device_no, NULL AS robot_no,
                {aggregates}, NULL AS unlinked, NULL AS ambiguous, NULL AS detail, NULL AS ordinal FROM scoped_jobs j
            UNION ALL
            SELECT 'daily', LEFT(j.end_time, 10), NULL, NULL, {aggregates}, NULL, NULL, NULL, NULL
                FROM scoped_jobs j WHERE j.valid_end_time GROUP BY LEFT(j.end_time, 10)
            UNION ALL
            (SELECT 'equipment', NULL, j.group_device_no, j.group_robot_no, {aggregates}, NULL, NULL, NULL, NULL
                FROM scoped_jobs j GROUP BY j.group_device_no, j.group_robot_no ORDER BY j.group_device_no, j.group_robot_no LIMIT 10001)
            UNION ALL
            (SELECT 'devices', NULL, j.group_device_no, NULL, {aggregates}, NULL, NULL, NULL, NULL
                FROM scoped_jobs j GROUP BY j.group_device_no ORDER BY j.group_device_no LIMIT 1001)
            UNION ALL
            SELECT 'association', NULL, NULL, NULL, {empty_metrics},
                COUNT(CASE WHEN o.owner_count IS NULL THEN 1 END), COUNT(CASE WHEN o.owner_count > 1 THEN 1 END), NULL, NULL
                FROM involved i LEFT JOIN owners o ON o.serial_number = i.serial_number"""
        params = (*values, *self.device_nos, *allocation_values)
        limit = 11371
        if breakdown:
            sql += self._job_branches(query, empty_metrics, breakdown)
            limit += 5 + 7 + 13  # Speed bands, top projects and months in a 366-day range.
            if breakdown == 'workpieces':
                params += (query.page_size, (query.page - 1) * query.page_size)
                limit += query.page_size
        groups: dict[str, list[dict]] = {name: [] for name in (
            'summary', 'daily', 'equipment', 'devices', 'association', 'workpieces', 'speeds', 'projects', 'monthly')}
        dimensions = {'summary': (), 'daily': ('production_date',), 'equipment': ('device_no', 'robot_no'), 'devices': ('device_no',)}
        rows = session.fetch(sql, params, limit=limit)
        for row in sorted(rows, key=lambda item: item['ordinal'] or 0):
            bucket = row.pop('bucket')
            detail = row.pop('detail')
            row.pop('ordinal')
            if detail is not None:
                groups[bucket].append(json.loads(detail))
            elif bucket == 'association':
                groups[bucket].append({key: row[key] for key in ('unlinked', 'ambiguous')})
            else:
                groups[bucket].append({key: value for key, value in row.items()
                                      if key in dimensions[bucket] or key not in ('production_date', 'device_no', 'robot_no', 'unlinked', 'ambiguous')})
        groups['daily'].sort(key=lambda row: row['production_date'])
        for bucket, keys in (('equipment', ('device_no', 'robot_no')), ('devices', ('device_no',))):
            groups[bucket].sort(key=lambda row: aggregate_sort_key(row, keys))
        return groups

    def jobs(self, session: MySqlSession, query: WeldingQuery, *, limit: int | None = None, total: int | None = None,
             workpiece_only: bool = False, workpiece_serials: tuple[str, ...] = (),
             bounds: tuple[str, str] | None = None) -> tuple[list[dict], int]:
        source, values = job_rows(query, device_nos=self.device_nos, workpiece_serials=workpiece_serials,
                                  windows=(bounds,) if bounds else (), details=True)
        predicate = 'id = task_id'
        if bounds is not None:
            predicate += ' AND valid_end_time'
        if workpiece_only:
            predicate += ' AND valid_end_time AND valid_serial_number'
        if total is None:
            total = int(session.fetch(f'SELECT COUNT(*) AS total FROM ({source}) j WHERE {predicate}', values, limit=1)[0]['total'])
        if limit is not None and total >= limit:
            return [], total
        column = {'time': 'end_time', 'length': 'weld_lenght', 'id': 'id'}[query.sort_by]
        direction = 'DESC' if query.descending else 'ASC'
        size = limit if limit is not None else query.page_size
        offset = 0 if limit is not None else (query.page - 1) * size
        # Use the source collation to map each job to the exact key returned by the grouped workpiece query.
        serial_cases = ' '.join('WHEN %s THEN %s' for _ in workpiece_serials)
        workpiece_key = f', CASE j.serial_number {serial_cases} END AS workpiece_serial' if serial_cases else ''
        serial_values = tuple(value for serial in workpiece_serials for value in (serial, serial))
        rows = session.fetch(f'''WITH scoped_jobs AS ({source}), selected_jobs AS (
            SELECT {JOB_FIELDS} FROM scoped_jobs WHERE {predicate}
            ORDER BY {column} {direction}, id {direction} LIMIT %s OFFSET %s),
            involved AS (SELECT DISTINCT serial_number FROM selected_jobs WHERE {valid_serial('serial_number')}),
            owners AS ({project_owners(self.device_nos)}),
            participants AS (
                SELECT task_id, JSON_ARRAYAGG(JSON_ARRAY(device_no, robot_no)) AS stations
                FROM (
                    SELECT DISTINCT s.task_id, s.device_no, s.robot_no
                    FROM scoped_jobs s JOIN selected_jobs j ON j.id = s.task_id
                ) selected_stations GROUP BY task_id)
            SELECT j.*, p.stations, {PROJECT_ASSIGNMENT}{workpiece_key} FROM selected_jobs j
            JOIN participants p ON p.task_id = j.id
            LEFT JOIN owners o ON o.serial_number = j.serial_number
            ORDER BY j.{column} {direction}, j.id {direction}''',
            (*values, size, offset, *self.device_nos, *serial_values), limit=size)
        for row in rows:
            stations = [{'device_no': device, 'robot_no': robot} for device, robot in json.loads(row['stations'])]
            row['stations'] = sorted(stations, key=lambda station: aggregate_sort_key(station, ('device_no', 'robot_no')))
        return rows, total

    @staticmethod
    def part_filters(query: WeldingQuery) -> tuple[str, tuple]:
        clauses, values = [], []
        for name, value in (('project_no', query.project_no), ('section_no', query.section_no),
                            ('part_no', query.part_no), ('state', query.part_state)):
            if value is not None and value != '':
                clauses.append(f'p.{name} = %s')
                values.append(value)
        return ' AND '.join(clauses), tuple(values)

    def part_scope(self, query: WeldingQuery, *, bounds: tuple[str, str] | None = None) -> tuple[str, tuple]:
        where, values = job_conditions(query.model_copy(update={'state': None}), 'part_job', self.device_nos,
                                       windows=(bounds,) if bounds else ())
        fields = part_select_fields('source_part', 'project_names.project_name')
        # Keep every owner of an involved serial until after ownership is counted.
        return (f'''WITH involved AS (
            SELECT part_job.serial_number, MAX({valid_time('part_job.end_time')}) AS has_valid_job
            FROM weld_info_table part_job WHERE {where} GROUP BY part_job.serial_number),
            project_names AS (
                SELECT NULLIF(TRIM(p.project_no), '') AS project_no,
                    MIN(NULLIF(TRIM(p.project_name), '')) AS project_name
                FROM weld_part_info_table p
                WHERE NULLIF(TRIM(p.project_no), '') IS NOT NULL
                GROUP BY NULLIF(TRIM(p.project_no), '')
            ),
            scoped_parts AS (SELECT {fields}, i.has_valid_job FROM weld_part_info_table source_part
                JOIN involved i ON i.serial_number = source_part.serial_number
                LEFT JOIN project_names ON project_names.project_no = NULLIF(TRIM(source_part.project_no), '')
                WHERE {valid_serial('source_part.serial_number')}{device_scope('source_part.device_no', self.device_nos)} LIMIT 18446744073709551615)''', (*values, *self.device_nos))

    def closing_part_count(self, session: MySqlSession, query: WeldingQuery, bounds: tuple[str, str]) -> int:
        scope, values = self.part_scope(query, bounds=bounds)
        own, own_values = self.part_filters(query)
        return session.fetch(f'{scope} SELECT COUNT(*) AS total FROM scoped_parts p WHERE p.has_valid_job AND ({own or "1=1"})',
                             (*values, *own_values), limit=1)[0]['total']

    def part_statistics(self, session: MySqlSession, query: WeldingQuery) -> tuple[list[dict], dict]:
        scope, values = self.part_scope(query)
        own, own_values = self.part_filters(query)
        sql = f'''{scope}, owners AS (SELECT serial_number, COUNT(*) AS owner_count FROM scoped_parts GROUP BY serial_number)
            SELECT 'totals' AS bucket, NULL AS project_no, NULL AS project_name, NULL AS part_count, NULL AS cumulative_actual_length_m,
                COUNT(*) AS part_row_count,
                COALESCE(SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END), 0) / 1000 AS part_actual_length_m,
                COALESCE(SUM(o.owner_count > 1), 0) AS ambiguous_part_rows,
                COALESCE(SUM(CASE WHEN p.used_time < 0 OR p.weld_used_time < 0 OR p.weld_used_time > p.used_time
                    OR p.weld_rate < 0 OR p.weld_rate > 1 OR p.arc_rate < 0 OR p.arc_rate > 1 THEN 1 ELSE 0 END), 0) AS invalid_part_rows
                FROM scoped_parts p JOIN owners o ON o.serial_number = p.serial_number WHERE {own or '1=1'}
            UNION ALL
            SELECT * FROM (SELECT 'project' AS bucket, p.project_no, MIN(p.project_name) AS project_name, COUNT(*) AS part_count,
                SUM(CASE WHEN p.reality_lenght >= 0 THEN p.reality_lenght ELSE 0 END) / 1000 AS cumulative_actual_length_m,
                NULL AS part_row_count, NULL AS part_actual_length_m, NULL AS ambiguous_part_rows, NULL AS invalid_part_rows
                FROM scoped_parts p JOIN owners o ON o.serial_number = p.serial_number
                WHERE p.has_valid_job AND o.owner_count = 1
                GROUP BY p.project_no ORDER BY part_count DESC, p.project_no LIMIT 101) projects
            ORDER BY bucket DESC, part_count DESC, project_no'''
        rows = session.fetch(sql, (*values, *own_values), limit=102)
        total_row = next(row for row in rows if row['bucket'] == 'totals')
        totals = {key: total_row[key] for key in ('part_row_count', 'part_actual_length_m', 'ambiguous_part_rows', 'invalid_part_rows')}
        if totals['ambiguous_part_rows']:
            totals['part_actual_length_m'] = None
        projects = [{key: row[key] for key in ('project_no', 'project_name', 'part_count', 'cumulative_actual_length_m')}
                    for row in rows if row['bucket'] == 'project']
        return projects, totals

    def parts(self, session: MySqlSession, query: WeldingQuery, *, limit: int | None = None, total: int | None = None) -> tuple[list[dict], int]:
        scope, values = self.part_scope(query)
        own, own_values = self.part_filters(query)
        values += own_values
        if total is None:
            total = int(session.fetch(f'{scope}\nSELECT COUNT(*) AS total FROM scoped_parts p WHERE {own or "1=1"}', values, limit=1)[0]['total'])
        if limit is not None and total >= limit:
            return [], total
        size = limit if limit is not None else query.page_size
        offset = 0 if limit is not None else (query.page - 1) * size
        column = {'time': 'end_time', 'length': 'reality_lenght', 'id': 'id'}[query.sort_by]
        direction = 'DESC' if query.descending else 'ASC'
        rows = session.fetch(f'{scope}\nSELECT {PART_FIELDS} FROM scoped_parts p WHERE {own or "1=1"} ORDER BY {column} {direction}, id {direction} LIMIT %s OFFSET %s', (*values, size, offset), limit=size)
        return rows, total

    def part(self, session: MySqlSession, part_id: int) -> dict | None:
        scope = device_scope("p.device_no", self.device_nos)
        values = (part_id, *self.device_nos)
        if self.device_nos:
            scope += f" AND EXISTS (SELECT 1 FROM weld_info_table j WHERE j.serial_number = p.serial_number AND j.device_no IN ({','.join('%s' for _ in self.device_nos)}))"
            values += self.device_nos
        fields = part_select_fields('p', 'project_names.project_name')
        rows = session.fetch(f'''WITH project_names AS (
            SELECT NULLIF(TRIM(source.project_no), '') AS project_no,
                MIN(NULLIF(TRIM(source.project_name), '')) AS project_name
            FROM weld_part_info_table source
            WHERE NULLIF(TRIM(source.project_no), '') IS NOT NULL
            GROUP BY NULLIF(TRIM(source.project_no), '')
        ) SELECT {fields} FROM weld_part_info_table p
            LEFT JOIN project_names ON project_names.project_no = NULLIF(TRIM(p.project_no), '')
            WHERE p.id = %s{scope}''', values, limit=1)
        return rows[0] if rows else None

    def seams(self, session: MySqlSession, part: dict, page: int, page_size: int) -> tuple[list[dict], int, bool]:
        serial = part['serial_number']
        if not serial or str(serial).strip().lower() in ('unknown', 'null'):
            return [], 0, True
        scope = device_scope('device_no', self.device_nos)
        values = (serial, *self.device_nos)
        owners = session.fetch(f'SELECT COUNT(*) AS total FROM weld_part_info_table WHERE serial_number = %s{scope}', values, limit=1)[0]['total']
        if owners != 1:
            return [], 0, True
        total = session.fetch(f'SELECT COUNT(*) AS total FROM welding_seam_info_table WHERE serial_number = %s{scope}', values, limit=1)[0]['total']
        if page_size > 100 and total >= page_size:
            return [], total, False
        rows = session.fetch(f'SELECT {SEAM_FIELDS} FROM welding_seam_info_table WHERE serial_number = %s{scope} ORDER BY riser_no, welding_seam_no, id LIMIT %s OFFSET %s', (*values, page_size, (page - 1) * page_size), limit=page_size)
        return rows, total, False

    def source_info(self, session: MySqlSession) -> dict:
        scope = device_scope("device_no", self.device_nos)
        rows = session.fetch(f'SELECT device_no FROM weld_info_table WHERE device_no >= 0{scope} GROUP BY device_no ORDER BY device_no LIMIT 1001', self.device_nos, limit=1001)
        updated = {table: session.fetch(f'SELECT MAX(update_date) AS updated_at FROM {table} WHERE 1=1{scope}', self.device_nos, limit=1)[0]['updated_at'] for table in TABLES}
        return {'devices': [row['device_no'] for row in rows[:1000]], 'updated_at': updated, 'devices_truncated': len(rows) > 1000}
