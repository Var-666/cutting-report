# PDM 清单首次导入

## 启动与切换

部署启动 Web 时，如果已经启用 PDM SQL Server 且 PostgreSQL 还没有生效清单，系统会使用当前配置的 PDM 数据源读取项目、目录和文件清单，并一次性提交至 PostgreSQL。清单发布后，设备派发页面读取 PostgreSQL 清单。以后启动直接使用已发布清单，PDM 文件新增和版本更新通过 [增量对接接口](PDM增量对接接口.md) 提交。

如 PDM 查询或源数据校验失败，日志记录 `PDM_CATALOG_IMPORT_FAILED`。文件派发仍读取原 PDM SQL Server；后续 Web 启动时可再次尝试首次导入。

## 取数范围

| 对象 | PDM SQL Server 来源 |
| --- | --- |
| 项目、船号、状态 | `dbo.BasicConfig_ProjectInfo` |
| 项目目录、父级、分类、排序 | `dbo.PDM_NCDocumentCatalog` |
| 文件名、目录及当前版本 | `dbo.PDM_DesignDocumentInfo` |
| 版本显示值 | `dbo.JDDR_PDM_NCDocumentVersion_Data` |
| 当前版本的 FO 相对路径及物理文件信息 | `dbo.PDM_DocumentFileInfo` |

入库范围为具有文档名、当前版本 ID 和 FO 路径记录的文件。单个文件路径格式异常时，仍保留该文件的清单记录，其余文件照常入库。物理文件按文档 ID 和版本 ID 匹配，同版本存在多行时按 `VersionNo` 降序、`FilePath` 和 `ID` 升序取第一行。导入只保存目录、版本和文件元数据，派发时才从 FO 获取文件内容。
