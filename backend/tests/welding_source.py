"""只向应用授予 SELECT。测试库保留设备厂商原始列名及时间文本。"""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import mysql.connector

from app.models.database_sources import DatabaseSourceConfig
from tests.site import database_port


def create_source(cursor) -> None:
    cursor.execute("""CREATE TABLE weld_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, weld_task_serial_number INT, weld_type INT, weld_speed DOUBLE,
        weld_lenght DOUBLE, wrap_angle_lenght DOUBLE, used_time DOUBLE, start_time CHAR(255),
        end_time CHAR(255), state INT, update_date DATETIME)""")
    cursor.execute("""CREATE TABLE weld_part_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), project_no CHAR(255), project_name CHAR(255),
        section_no CHAR(255), part_no CHAR(255), device_no INT, theory_lenght DOUBLE,
        reality_lenght DOUBLE, weld_rate DOUBLE, arc_rate DOUBLE, used_time DOUBLE, weld_used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME)""")
    cursor.execute("""CREATE TABLE welding_seam_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, theory_lenght DOUBLE, reality_lenght DOUBLE, used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME)""")
    for table in ("production_stats", "weld_plan_info_table"):
        cursor.execute(f"CREATE TABLE {table} (id INT PRIMARY KEY, update_date DATETIME)")


def seed_shift(cursor) -> None:
    cursor.execute("""INSERT INTO weld_part_info_table (id, serial_number, project_no, project_name, update_date)
        VALUES (1, 'BROWSER-WELD-001', 'BROWSER-WELD', '船体分段', '2026-08-18 12:00:00')""")
    cursor.execute("""INSERT INTO weld_info_table
        (id, serial_number, device_no, robot_no, weld_type, weld_lenght, used_time,
         start_time, end_time, state, update_date) VALUES
        (1, 'BROWSER-WELD-001', 0, 0, 1, 2500, 1800, '2026-08-18 10:00:00', '2026-08-18 10:30:00', 0, '2026-08-18 11:00:00'),
        (2, 'BROWSER-WELD-001', 1, 0, 1, 2500, 1800, '2026-08-18 10:00:00', '2026-08-18 10:30:00', 0, '2026-08-18 11:01:00'),
        (3, 'BROWSER-WELD-001', 0, 1, 1, 1500, 900, '2026-08-18 13:00:00', '2026-08-18 13:15:00', 0, '2026-08-18 14:00:00'),
        (4, 'NIGHT-002', 0, 1, 1, 3000, 600, '2026-08-18 23:50:00', '2026-08-19 00:00:00', 0, '2026-08-19 00:01:00')""")


@contextmanager
def welding_source(
    *, counters: bool = False, seed: Callable = seed_shift
) -> Iterator[DatabaseSourceConfig]:
    port = database_port("TEST_MYSQL_PORT")
    name = "weld_" + uuid4().hex[:20]
    password = uuid4().hex
    with (
        mysql.connector.connect(
            host="127.0.0.1", port=port, user="root", password="weld-local-test-only", autocommit=True
        ) as admin,
        admin.cursor() as cursor,
        ExitStack() as cleanup,
    ):
        cursor.execute(f"CREATE DATABASE {name}")
        cleanup.callback(cursor.execute, f"DROP DATABASE {name}")
        cursor.execute(f"CREATE USER '{name}'@'%' IDENTIFIED BY %s", (password,))
        cleanup.callback(cursor.execute, f"DROP USER '{name}'@'%'")
        cursor.execute(f"GRANT SELECT ON {name}.* TO '{name}'@'%'")
        cursor.execute(f"USE {name}")
        create_source(cursor)
        seed(cursor)
        if counters:
            # 设备计时器固定在厂商库中。只清理由本次浏览器服务创建的库。
            cursor.execute("CREATE DATABASE xirobot")
            cleanup.callback(cursor.execute, "DROP DATABASE xirobot")
            table = "xirobot.common_para_table_production_data_magnet_server"
            cursor.execute(
                f"CREATE TABLE {table} (id INT PRIMARY KEY, para_station TEXT, para_name TEXT, para_0 TEXT)"
            )
            cursor.execute(f"""INSERT INTO {table} VALUES
                (1, '设备0-2026.8.18-运行时间', 'dTime', '7200'),
                (2, '设备0-2026.8.18-更新时间', 'strUpdateTime', '2026-08-18 12:00:00')""")
            cursor.execute(f"GRANT SELECT ON {table} TO '{name}'@'%'")
        yield DatabaseSourceConfig(
            id="welding-production",
            name="焊接",
            engine="mysql",
            host="127.0.0.1",
            port=port,
            database=name,
            username=name,
            password=password,
        )
