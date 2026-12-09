from datetime import date
import sqlite3
import pytest
import sqlglot
from app.modules.pdm.statistics_repository import PdmStatisticsRepository
from app.models.pdm_statistics import PdmStatisticsQuery


DOCUMENT_PROFESSIONS = ['总体', '外舾', '内装', '船体', '轮机', '电气', '船管', '工法']


DOCUMENT_CATEGORIES = {
    'equipment': ['技术协议-按设备计', '技术协议-按协议计', '设备认可图', '设备工作资料', '设备完工资料'],
    'drawing': ['预审图', '送审图', '船东退审图', '船检退审图', 'O版图', '详设下发图', '完工图'],
}


class ReadOnlySource:
    """Execute the repository's SQL against isolated rows with T-SQL date conversion emulated."""
    def __init__(self):
        self.db = sqlite3.connect(':memory:', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        def parse_date(value):
            try:
                return date.fromisoformat(str(value).strip()[:10]).isoformat()
            except ValueError:
                return None
        self.db.create_function('pdm_date', 1, parse_date)
        self.db.create_function('pdm_raw', 1, lambda value: str(value).strip() or None if value is not None else None)
        self.db.executescript('''
            CREATE TABLE PDM_DocumentType(ID TEXT, Name TEXT, DesignDocType INTEGER);
            CREATE TABLE BasicConfig_ProjectInfo(ID TEXT, ProjectInfoName TEXT, ShipNo TEXT);
            CREATE TABLE PDM_DesignProfessional(ID TEXT, Name TEXT);
            CREATE TABLE PDM_DesignDocumentInfo(ID TEXT, DocumentTypeID TEXT, ProjectInfoID TEXT,
                DesignProfessionalID TEXT, ISAbandoned INTEGER, ArchivedTargetDate TEXT,
                ArchivedFeedBackDate TEXT, ResponsiblePerson TEXT,
                Custom7 TEXT, Custom11 TEXT, Custom12 TEXT, Custom13 TEXT, Custom14 TEXT,
                Custom15 TEXT, Custom16 TEXT, Custom17 TEXT);
            INSERT INTO PDM_DocumentType VALUES ('a','设备审批表',7),('b','设备技术协议',7),
                ('c','详设预审图',0),('d','详细设计',0),('e','完工文档',10),('a2','设备审批表',7);
            INSERT INTO BasicConfig_ProjectInfo VALUES ('p1','项目一','S1'),('p2','项目二','S2');
            INSERT INTO PDM_DesignProfessional VALUES ('f1','船体'),('f2','轮机');
        ''')
        self.sql = []

    def add(self, ident, type_id='a', project='p1', profession='f1', plan='2026-11-05', actual='2026-11-04', abandoned=0, owner='甲'):
        self.db.execute('INSERT INTO PDM_DesignDocumentInfo VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (ident, type_id, project, profession, abandoned, plan, actual, owner, '高', '机舱', 'A', '1', '是', '设计院', '一区', '结构'))

    def fetch_all(self, sql, parameters):
        self.sql.append((sql, parameters))
        sql = sql.replace(PdmStatisticsRepository.PLAN_DATE, 'pdm_date(d.ArchivedTargetDate)')
        sql = sql.replace(PdmStatisticsRepository.ACTUAL_DATE, 'pdm_date(d.ArchivedFeedBackDate)')
        sql = sql.replace(PdmStatisticsRepository.PLAN_VALUE, 'pdm_raw(d.ArchivedTargetDate)')
        sql = sql.replace(PdmStatisticsRepository.ACTUAL_VALUE, 'pdm_raw(d.ArchivedFeedBackDate)')
        parsed = sqlglot.parse_one(sql.replace('dbo.', ''), read='tsql')
        parsed = parsed.transform(lambda node: sqlglot.exp.Literal.string(node.this) if isinstance(node, sqlglot.exp.National) else node)
        if sql.startswith(PdmStatisticsRepository.PROJECT_OPTIONS):
            for addition in list(parsed.find_all(sqlglot.exp.Add)):
                addition.replace(sqlglot.exp.DPipe(this=addition.this, expression=addition.expression))
        converted = parsed.sql(dialect='sqlite')
        parameters = tuple(value.isoformat() if isinstance(value, date) else value for value in parameters)
        return [dict(row) for row in self.db.execute(converted, parameters)]


@pytest.fixture
def source():
    result = ReadOnlySource()
    yield result
    result.db.close()


def query(**changes):
    values = dict(document_kinds=['equipment', 'drawing'], start_date='2026-11-01', end_date='2026-11-10')
    values.update(changes)
    return PdmStatisticsQuery.model_validate(values)
