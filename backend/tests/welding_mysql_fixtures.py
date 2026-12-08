"""Schema shared by MySQL integration and browser fixtures."""


def create_welding_tables(cursor):
    cursor.execute('''CREATE TABLE weld_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, weld_task_serial_number INT, weld_type INT, weld_speed DOUBLE,
        weld_lenght DOUBLE, wrap_angle_lenght DOUBLE, used_time DOUBLE, start_time CHAR(255),
        end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(end_time), INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('''CREATE TABLE weld_part_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), project_no CHAR(255), project_name CHAR(255),
        section_no CHAR(255), part_no CHAR(255), device_no INT, theory_lenght DOUBLE,
        reality_lenght DOUBLE, weld_rate DOUBLE, arc_rate DOUBLE, used_time DOUBLE, weld_used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('''CREATE TABLE welding_seam_info_table (
        id INT PRIMARY KEY, serial_number CHAR(255), device_no INT, robot_no INT, riser_no INT,
        welding_seam_no INT, theory_lenght DOUBLE, reality_lenght DOUBLE, used_time DOUBLE,
        start_time CHAR(255), end_time CHAR(255), state INT, update_date DATETIME,
        INDEX(serial_number), INDEX(update_date))''')
    cursor.execute('CREATE TABLE production_stats (id INT PRIMARY KEY, update_date DATETIME)')
    cursor.execute('CREATE TABLE weld_plan_info_table (id INT PRIMARY KEY, update_date DATETIME)')
