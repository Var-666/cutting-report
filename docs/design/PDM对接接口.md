# PDM 与产报系统接口文档

第 1～4 节记录现有接口。[第 5 节](#5-pdm-增量对接设计待实现)是待实现的对接设计。

## 1. 接口使用步骤

1. PDM 从内网调用，接口 URL 中的 `{产报服务地址}` 替换成 PDM 服务器能访问的产报地址。请求体为 UTF-8 JSON，请求头使用 `Content-Type: application/json`。
2. 首次调用 [2.1 全量推送](#21-全量推送)，同步约定范围内的项目、目录和文件。收到成功回执后，记下 `data.revision`。
3. 发现新版时，先调用 [2.2 加工状态查询](#22-加工状态查询)查**旧版**。旧版可以替换时，再调用 [2.3 文件增量更新](#23-文件增量更新)提交新版。全量同步涉及换版时也先查询，已开切的文件继续提交旧版信息。

下面三个接口使用同一份示例文件 `Z806C080A001.gen`，演示从 V1 更新到 V2。联调时请换成 PDM 的真实编号和文件路径。

## 2. 接口说明

### 2.1 全量推送

**接口 URL** `POST {产报服务地址}/api/v1/integrations/pdm/catalog-snapshots`

**参数类型** `application/json`

**接口描述**

首次接入或新增项目、目录、文件时，提交双方约定范围内的完整清单。已有的项目、目录和文件也要提交。每个文档只提交一个当前允许派发的版本。

#### 请求参数

| 名称 | 类型 | 是否必选 | 默认值 | 描述 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `snapshot_id` | string | 是 | 无 | 全量提交编号 | 由 PDM 为每次新提交分配 |
| `revision` | integer | 是 | 无 | 清单同步序号 | 首次可用 `1`，后续全量使用高于当前生效值的序号 |
| `projects` | object[] | 是 | 无 | 项目列表 | 包含约定范围内的所有项目 |

**项目、目录和文件**

| 名称 | 类型 | 是否必选 | 默认值 | 描述 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `projects[].project_id` | string | 是 | 无 | 项目 ID | 取 `p.ID` |
| `projects[].project_name` | string | 是 | 无 | 项目名称 | 取 `p.ProjectInfoName` |
| `projects[].ship_no` | string / null | 是 | 无 | 船号 | 取 `p.ShipNo`。需要派发的项目须提供实际船号 |
| `projects[].catalogs` | object[] | 是 | 无 | 项目目录列表 | 按 `c.ProjectInfoID = p.ID` 收集目录 |
| `projects[].files` | object[] | 是 | 无 | 项目文件列表 | 按 `a.ProjectInfoID = p.ID` 收集文档，每个文档提交一个可派发版本 |
| `catalogs[].catalog_id` | string | 是 | 无 | 目录 ID | 取 `c.ID`，在同一项目内唯一 |
| `catalogs[].parent_id` | string / null | 是 | 无 | 上级目录 ID | 取 `c.ParentID`。根目录填 `null` |
| `catalogs[].title` | string | 是 | 无 | 目录名称 | 取 `c.Title` |
| `catalogs[].sort_sn` | number | 否 | null | 同级排序号 | 取 `c.SortSN` |
| `files[].document_id` | string | 是 | 无 | 文档 ID | 取 `a.ID`，在整份清单中唯一 |
| `files[].catalog_id` | string | 是 | 无 | 所属目录 ID | 取 `a.FileID`，对应同一项目 `catalogs` 中的 `c.ID` |
| `files[].document_no` | string | 是 | 无 | 原文件名 | 取 `a.DocumentNo`，如 `Z806C080A001.gen` |
| `files[].version_id` | string | 是 | 无 | 获准派发的版本 ID | 同步当前版时取 `a.VersionID`。需要保留旧版时提交旧版 ID |
| `files[].version` | string | 否 | null | 展示版本号 | 取选中版本对应的 `v.Version`，如 `V1`。省略或为空时，派发命名使用 `version_id` |
| `files[].file_path` | string | 是 | 无 | FO 文件路径 | 取选中版本的 `f.FilePath`，使用真实相对路径 |

#### PDM 数据库字段来源

| 别名 | 表名 | 用途 |
| --- | --- | --- |
| `p` | `dbo.BasicConfig_ProjectInfo` | 项目、船号和项目状态 |
| `c` | `dbo.PDM_NCDocumentCatalog` | 项目目录、父级和排序 |
| `a` | `dbo.PDM_DesignDocumentInfo` | 文档、所属项目、所属目录和当前版本 ID |
| `v` | `dbo.JDDR_PDM_NCDocumentVersion_Data` | 通过 `v.ID = version_id` 取得展示版本号 |
| `f` | `dbo.PDM_DocumentFileInfo` | 通过 `f.DocumentID = a.ID` 和 `f.VersionID = version_id` 取得该版本的物理文件 |

先确定每份文档允许派发的 `version_id`，再用这个 ID 关联版本表和物理文件表。如果保留 V1，`version` 和 `file_path` 也从 V1 对应记录读取。同一文档和版本有多条物理记录时，按 `f.VersionNo` 降序、`f.FilePath` 升序、`f.ID` 升序取第一条。获准派发的版本须有对应的 FO 相对路径。

`snapshot_id` 和 `revision` 由 PDM 提交方生成。其他可随全量提交的字段来源见 [3.1 可选字段](#31-可选字段)。

#### 全量取数 SQL

PDM 先读取全部项目，再逐项目取目录和文件。文件每次读 50 条，读取完后由 PDM 组装成**一份**全量请求。`snapshot_id` 和 `revision` 由 PDM 生成。项目、目录和文件分别放进 `projects`、`catalogs` 和 `files` 数组，根目录的 `parent_id` 保留为 `null`。

**第一步 查询全部项目**

```sql
SELECT CONVERT(nvarchar(128), p.ID) AS project_id,
       p.ProjectInfoName AS project_name,
       NULLIF(LTRIM(RTRIM(p.ShipNo)), N'') AS ship_no
FROM dbo.BasicConfig_ProjectInfo AS p
ORDER BY p.ShipNo, p.ID;
```

**第二步 按项目查询目录**

`@ProjectId` 使用第一步返回的项目 ID。每个项目执行一次，返回结果放进该项目的 `catalogs`。

```sql
SELECT CONVERT(nvarchar(128), c.ID) AS catalog_id,
       CONVERT(nvarchar(128), parent_catalog.ID) AS parent_id,
       c.Title AS title,
       CONVERT(float, c.SortSN) AS sort_sn
FROM dbo.PDM_NCDocumentCatalog AS c
LEFT JOIN dbo.PDM_NCDocumentCatalog AS parent_catalog
    ON parent_catalog.ID = c.ParentID
   AND parent_catalog.ProjectInfoID = c.ProjectInfoID
WHERE c.ProjectInfoID = @ProjectId
ORDER BY COALESCE(c.SortSN, 0), c.Title, c.ID;
```

**第三步 分批查询项目的文件**

第一页使用下面的 SQL，后续每页追加注释中的条件。`@AfterDocumentId` 填上一页数据库结果**最后一行**的 `document_id`，即使那一行因为缺少文件路径而未纳入清单。返回少于 50 行时，这个项目的读取结束。

```sql
;WITH page AS (
    SELECT TOP (50) a.ID, a.FileID, a.DocumentNo, a.VersionID
    FROM dbo.PDM_DesignDocumentInfo AS a
    WHERE a.ProjectInfoID = @ProjectId
      AND a.VersionID IS NOT NULL
      -- 后续页追加 AND a.ID > @AfterDocumentId
    ORDER BY a.ID
)
SELECT CONVERT(nvarchar(128), d.ID) AS document_id,
       CONVERT(nvarchar(128), d.FileID) AS catalog_id,
       d.DocumentNo AS document_no,
       CONVERT(nvarchar(128), f.VersionID) AS version_id,
       CONVERT(nvarchar(128), v.Version) AS [version],
       CONVERT(nvarchar(128), f.ID) AS physical_file_id,
       CONVERT(nvarchar(128), f.VersionID) AS physical_version_id,
       f.FilePath AS file_path
FROM page AS d
LEFT JOIN dbo.JDDR_PDM_NCDocumentVersion_Data AS v ON v.ID = d.VersionID
OUTER APPLY (
    SELECT TOP (1) pf.ID, pf.VersionID, pf.FilePath
    FROM dbo.PDM_DocumentFileInfo AS pf
    WHERE pf.DocumentID = d.ID AND pf.VersionID = d.VersionID
    ORDER BY pf.VersionNo DESC, pf.FilePath, pf.ID
) AS f
ORDER BY d.ID;
```

一页读完后，先按下节补齐需要保留的旧版信息，再筛选可派发文件。文件须有原文件名、版本 ID 和 FO 路径，并且目录 ID 要在同一项目的 `catalogs` 里。全量发送前，如发现上一份清单中的文件缺少这些值，先核对 PDM 数据，避免漏项。

**需要保留旧版时**

从上一份生效清单取得 `document_id` 和获准保留的旧版 ID，用下面的 SQL 查询版本和 FO 路径。用结果填写该文件的版本字段。`@DocumentId` 和 `@RetainedVersionId` 由 PDM 提供。即使当前版查询没有返回该文档，完整清单里也要保留它的旧版。如果旧版缺少对应的 FO 路径，先核对该文档。

```sql
SELECT CONVERT(nvarchar(128), f.VersionID) AS version_id,
       CONVERT(nvarchar(128), v.Version) AS [version],
       CONVERT(nvarchar(128), f.ID) AS physical_file_id,
       CONVERT(nvarchar(128), f.VersionID) AS physical_version_id,
       f.FilePath AS file_path
FROM (
    SELECT TOP (1) pf.ID, pf.VersionID, pf.FilePath
    FROM dbo.PDM_DocumentFileInfo AS pf
    WHERE pf.DocumentID = @DocumentId
      AND pf.VersionID = @RetainedVersionId
    ORDER BY pf.VersionNo DESC, pf.FilePath, pf.ID
) AS f
LEFT JOIN dbo.JDDR_PDM_NCDocumentVersion_Data AS v ON v.ID = f.VersionID;
```

#### 示例

以下请求把文件 V1 放到 `船体 → GEN` 目录。

```json
{
  "snapshot_id": "pdm-snapshot-001",
  "revision": 1,
  "projects": [
    {
      "project_id": "P001",
      "project_name": "示例项目",
      "ship_no": "CMIP-F262004",
      "catalogs": [
        {"catalog_id": "C001", "parent_id": null, "title": "船体", "sort_sn": 1},
        {"catalog_id": "C002", "parent_id": "C001", "title": "GEN", "sort_sn": 2}
      ],
      "files": [
        {
          "document_id": "D001",
          "catalog_id": "C002",
          "document_no": "Z806C080A001.gen",
          "version_id": "VER-001",
          "version": "V1",
          "file_path": "P001/GEN/Z806C080A001_V1.gen"
        }
      ]
    }
  ]
}
```

#### 返回结果

成功返回 `HTTP 200`。`data.snapshot_id` 是提交编号，`data.revision` 是本次同步序号。校验失败时继续使用上一份已生效的清单。

```json
{
  "success": true,
  "data": {"snapshot_id": "pdm-snapshot-001", "revision": 1},
  "request_id": "req-snapshot-001"
}
```

### 2.2 加工状态查询

**接口 URL** `POST {产报服务地址}/api/v1/integrations/pdm/processing-status`

**参数类型** `application/json`

**接口描述**

按文件名查询派发和加工状态。PDM 发现 V2 时，查询当前清单里的 V1，按状态决定是否推送 V2。

#### 请求参数

| 名称 | 类型 | 是否必选 | 默认值 | 描述 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `file_names` | string[] | 是 | 无 | 完整派发文件名 | 每次 1 至 100 个。每项最多 255 字符，带扩展名，不能带目录、控制字符或首尾空格 |

标准文件的派发名格式为 `船号_分段号_版本_原文件名`。本例从 `Z806C080A001.gen` 取分段号 `806C`。版本优先取 `version`，为空时取 `version_id`，`1`、`V1` 和 `v1` 都写作 `V1`。匹配完整名称时忽略大小写。

同一文档的展示版本号可能重复时，请统一省略 `version`，用 `version_id` 区分派发名。非标准文件的分段可能在派发时填写，请向产报对接方确认实际派发名。

#### 示例

```json
{
  "file_names": ["CMIP-F262004_806C_V1_Z806C080A001.gen"]
}
```

#### 返回结果

请求成功处理后返回 `HTTP 200`。`data` 的顺序和数量与 `file_names` 一致。`file_name` 是原请求的文件名，`status` 是整数或 `null`，无法判断时附带 `error`。

```json
{
  "success": true,
  "data": [
    {"file_name": "CMIP-F262004_806C_V1_Z806C080A001.gen", "status": 0}
  ],
  "request_id": "req-processing-001"
}
```

| `status` | 含义 | PDM 怎么处理 |
| --- | --- | --- |
| `0` | 未派发 | 可以提交新版 |
| `1` | 已派发，在有效查询范围内未找到开切记录 | 确认旧版派发已撤销，再取一次状态 |
| `2` | 正在加工 | 保留旧版 |
| `3` | 本次加工已结束 | 保留旧版 |
| `null` | 本次无法判断 | 看这一项的 `error`，核实后再决定 |

同一文件名匹配多次派发时，状态优先级为 `3 > 2 > 1 > 0`。已确认有 `3` 时返回 `3`。查询失败可能改变最终结果时返回 `null`。

### 2.3 文件增量更新

**接口 URL** `PATCH {产报服务地址}/api/v1/integrations/pdm/files`

**参数类型** `application/json`

**接口描述**

旧版可以替换后，提交已有文件的新版本。增量只更新本次提交的文件，文件名和所属目录沿用当前清单。新增文档或目录通过全量推送同步。

#### 请求参数

| 名称 | 类型 | 是否必选 | 默认值 | 描述 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `request_id` | string | 是 | 无 | 增量提交编号 | 由 PDM 为每次新提交分配 |
| `revision` | integer | 是 | 无 | 清单同步序号 | 当前生效值加一，本例从 `1` 到 `2` |
| `files` | object[] | 是 | 无 | 待更新文件列表 | 每批 1 至 100 项。同一文档只提交一次 |
| `files[].project_id` | string | 是 | 无 | 项目 ID | 与当前清单一致 |
| `files[].document_id` | string | 是 | 无 | 文档 ID | 与当前清单一致 |
| `files[].expected_version_id` | string | 是 | 无 | 当前旧版 ID | 本例为 `VER-001` |
| `files[].version_id` | string | 是 | 无 | 新版 ID | 本例为 `VER-002` |
| `files[].version` | string | 否 | null | 新版展示版本号 | 如 `V2` |
| `files[].file_path` | string | 是 | 无 | 新版 FO 文件路径 | 填新版的真实相对路径 |

填写新版的可选版本字段时，以本次提交为准，省略的版本字段会清空。

#### 示例

查询结果允许替换 V1 后，把同一文档更新到 V2。

```json
{
  "request_id": "pdm-update-002",
  "revision": 2,
  "files": [
    {
      "project_id": "P001",
      "document_id": "D001",
      "expected_version_id": "VER-001",
      "version_id": "VER-002",
      "version": "V2",
      "file_path": "P001/GEN/Z806C080A001_V2.gen"
    }
  ]
}
```

#### 返回结果

成功返回 `HTTP 200`。`data.updated_count` 是更新的文件数。批次内任一文件发生冲突时，整批都不生效。

```json
{
  "success": true,
  "data": {"request_id": "pdm-update-002", "revision": 2, "updated_count": 1},
  "request_id": "req-update-002"
}
```

## 3. 通用规则

- 全量和增量共用 `revision`，取 `1` 至 `9223372036854775807` 的 JSON 整数。全量可跳号，增量用当前生效值加一。
- 项目、目录、文档和版本等 ID 使用 PDM 原值。各类请求编号和 ID 都是 1 至 128 字符的字符串。表中标为必选且允许 `null` 的字段仍须提交。
- `file_path` 最长 2048 字符，相对于 FO 根目录，建议使用 `/` 分隔。`document_no` 使用 PDM 原文件名，`file_names` 使用派发后的完整名称。
- 全量的 `snapshot_id` 和增量的 `request_id` 共用唯一编号。提交超时时，用原编号、原序号和原报文重试。若原请求已生效，会返回同一份业务回执。报文变化时分配新编号。
- 成功响应的 `success` 固定为 `true`，业务结果放在 `data`。增量响应的 `data.request_id` 是 PDM 提交的编号。最外层 `request_id` 用于追踪请求，与响应头 `X-Request-ID` 一致。调用方可通过同名请求头提供 1 至 96 个英文字母、数字或 `._:-` 字符作为追踪号。

### 3.1 可选字段

下列字段可以省略，默认值均为 `null`。增量只使用其中的文件版本扩展字段。

数据库字段按表内顺序对应接口字段，表别名见 [PDM 数据库字段来源](#pdm-数据库字段来源)。

| 对象 | 名称 | 类型 | 数据库字段 |
| --- | --- | --- | --- |
| 项目 | `state` | string / integer | `p.State` |
| 目录 | `catalog_type`、`classification_type` | string / integer | `c.Type`、`c.ClassificationType` |
| 文档 | `document_cname`、`document_ename`、`pbs_info` | string | `a.DocumentCName`、`a.DocumentEName`、`a.PBSInfo` |
| 文档 | `operator`、`operator_job_no`、`operate_time`、`operation_type` | string | `a.Operator`、`a.OperatorJobNo`、`a.OperateTime`、`a.Custom1` |
| 文档 | `downloaded_by`、`downloaded_by_job_no`、`downloaded_at`、`downloaded_version`、`custom6` | string | `a.Custom2`、`a.Custom3`、`a.Custom4`、`a.Custom5`、`a.Custom6` |
| 文档 | `document_state` | string / integer | `a.DocumentState` |
| 文件版本 | `physical_file_id`、`physical_version_id` | string | `f.ID`、`f.VersionID`。提供 `physical_version_id` 时须与 `version_id` 相同 |
| 文件版本 | `physical_version_no`、`physical_file_type` | string / integer | `f.VersionNo`、`f.FileType` |
| 文件版本 | `physical_file_name`、`physical_file_date`、`physical_file_operator` | string | `f.FileName`、`f.FileDate`、`f.FileOperator` |
| 文件版本 | `physical_file_operator_job_no`、`physical_page_size`、`physical_version_code` | string | `f.FileOperatorJobNo`、`f.PageSize`、`f.VersionCode` |
| 文件版本 | `physical_file_count` | integer | 统计 `f` 中同一文档、同一版本的物理文件记录数 |

### 3.2 错误返回

| HTTP 状态码 | 说明 | 怎么处理 |
| --- | --- | --- |
| `422` | 请求格式或数据有误 | 看 `detail`。检查必填字段、目录关系、文件路径，以及全量是否漏传已有条目 |
| `409` | 同步序号、版本或派发状态冲突 | 看 `detail`，按下表处理 |

`HTTP 409` 的返回示例为 `{"detail":"FILE_VERSION_CONFLICT:D001"}`。

| `detail` | 怎么处理 |
| --- | --- |
| `SNAPSHOT_ID_CONFLICT` | 该编号已用于其他内容，核对原报文和编号 |
| `STALE_REVISION` | 核对当前生效的同步序号 |
| `FULL_SNAPSHOT_REQUIRED` | 先完成首次全量推送 |
| `REVISION_GAP` | 增量跳号，核对并补交遗漏的变更 |
| `FILE_NOT_IN_CATALOG:<document_id>` | 核对文档归属，新增文档走全量 |
| `FILE_VERSION_CONFLICT:<document_id>` | 当前旧版已变化，核对版本后再决定是否更新 |
| `OLD_DISPATCH_ACTIVE:<document_id>` | 旧版仍在派发或队列中，处理旧任务后再查状态 |
| `OLD_VERSION_STARTED:<document_id>` | 旧版已经开切，保留旧版 |
| `OLD_DISPATCH_UNCONFIRMED:<document_id>` | 旧版派发结果待核实，确认后再提交 |

加工状态批量查询里，单个文件无法判断时，HTTP 仍返回 `200`，该文件返回 `status: null` 和以下 `error` 之一。同批其他文件各自返回结果。

| `error` | 含义 |
| --- | --- |
| `DISPATCH_UNCONFIRMED` | 派发结果待确认 |
| `MAGIC_BOX_TIMEOUT` | 加工历史查询超时 |
| `MAGIC_BOX_UNAVAILABLE` | 加工历史暂时不可查询 |
| `HISTORY_INCOMPLETE` | 加工历史缺失或查询范围不足 |
| `AMBIGUOUS_MATCH` | 加工记录归属无法确认 |

## 4. 联调检查

1. 首次全量推送后，选一个已知项目核对目录、文件和当前版本，再下载一份文件核对 FO 路径。
2. 用一份可以替换的文件走完查询 V1、提交 V2、刷新清单。确认只有提交的文件更新到 V2。
3. 用一份已经开切的文件检查查询返回 `2` 或 `3`，确认 PDM 保留旧版。

## 5. PDM 增量对接设计（待实现）

### 5.1 概述

产报侧从已配置的 PDM SQL Server 只读导出项目、目录和文件版本，按现有全量发布流程首次入库。入库时使用同一版本的展示版本号和 FO 路径。双方以本次导入的文件版本及发布回执中的 `revision` 为增量起点。产报先完成新版接口联调，再发布首份清单。发布后派发页改读 PostgreSQL，实际文件继续从 FO 下载。

PDM 日常调用两个接口。新增文件直接提交 `create`。已有文件换版时，先按文档 ID 和旧版 ID 查加工状态，确认可以换版后再提交 `update`。首次导入由产报侧执行。

### 5.2 接口定义

#### 5.2.1 查询旧版加工状态

`POST /api/v1/integrations/pdm/processing-status`，请求体为 JSON。

| 名称 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `files` | object[] | 是 | 每批 1～100 项 |
| `files[].document_id` | string | 是 | PDM 文档 ID，对应 `PDM_DesignDocumentInfo.ID` |
| `files[].old_version_id` | string | 是 | 要查询的旧版 ID，用数据库版本 ID |

产报按 `document_id` 和 `old_version_id` 查找真实派发记录，用每条任务保存的实际上传文件名，结合目标机床及派发时间查询魔盒。无分段的任务和旧命名里的 `VV` 按当时保存的名称查询。同一版本有多次派发时分别检查，沿用状态归并优先级 `3 > 2 > 1 > 0`。已发现相关派发，但实际上传名缺失、结果待确认或加工记录无法唯一归属时，返回 `null`。能够确认有一次加工已结束时，返回 `3`。

#### 5.2.2 新增文件与更新版本

`PATCH /api/v1/integrations/pdm/files`，请求体为 JSON。

| 名称 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `request_id` | string | 是 | PDM 生成的批次唯一编号 |
| `revision` | integer | 是 | 当前生效序号加一 |
| `files` | object[] | 是 | 每批 1～100 项，每个文档 ID 只能出现一次 |
| `files[].operation` | string | 是 | `create` 新增文件，`update` 更新已有文件版本 |
| `files[].project_id` | string | 是 | PDM 项目 ID，项目须已在产报清单中 |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | `create` | PDM 原文件名，含扩展名。换版时沿用已入库的文件名 |
| `files[].catalog_path` | string | `create` | 从项目根开始的目录路径，例如 `船体/410S/板材/Gen指令`。换版时沿用已入库的目录 |
| `files[].old_version_id` | string | `update` | 当前在产报生效的旧版 ID，与查询加工状态时传入的值一致 |
| `files[].new_version_id` | string | 是 | 新增或换版后生效的版本 ID |
| `files[].version` | string / null | 否 | 新版本的展示版本号，例如 `V2` |
| `files[].file_path` | string | 是 | 新版本对应的 FO 相对路径 |

- **新增文件。** 文档 ID 必须尚未入库。产报在指定项目下逐级定位 `catalog_path`，复用已有目录，创建缺失目录，并把文档挂到路径末级。调用方传可见的目录层级。对于首次导入时在页面隐藏的项目同名根节点，产报用该节点作为解析起点。同一个父目录下有多个同名目录时返回冲突。
- **目录路径。** 路径层数随项目目录变化。产报先按 `/` 分层，再解码目录名中的 `%2F` 和 `%25`。例如 `船体/410S/钢板%2F薄板` 的末级目录名为 `钢板/薄板`。产报自行维护目录 ID 和父目录 ID。
- **更新版本。** 文档必须属于请求中的项目，且当前版本必须等于 `old_version_id`。PDM 提交前按第 5.3 节的状态判断是否换版。产报写入时再次校验本地旧版派发状态，并将版本字段和 FO 路径更新为这次提交的值。
- **整批提交。** 一批可同时包含 `create` 和 `update`。目录创建、文件写入和序号记录在同一事务中完成。任一条冲突时整批回滚。请求超时用原编号、序号和报文重试，已生效的请求返回原回执。修改报文时使用新编号。

### 5.3 响应说明

**加工状态查询**成功返回 HTTP `200`。响应的 `data` 按请求顺序返回，每项包含 `document_id`、`old_version_id` 和 `status`。状态无法判断时，该项还带 `error`。

| 状态 | 含义 | PDM 处理方式 |
| --- | --- | --- |
| `0` | 查不到该文档和版本的派发记录 | 可以提交新版 |
| `1` | 已派发，在有效查询范围内未找到开切记录 | 确认撤销后重新查询 |
| `2` | 正在加工 | 保留旧版 |
| `3` | 加工已结束 | 保留旧版 |
| `null` | 本次无法确定 | 查看该项的 `error`，核实后再决定 |

**文件增量更新**成功返回 HTTP `200`。两种成功响应的外层都包含 `success`、`data` 和用于追踪的 `request_id`。更新回执的 `data` 包含以下字段。

| 字段 | 含义 |
| --- | --- |
| `request_id` | PDM 提交的批次编号 |
| `revision` | 本次生效的清单序号 |
| `created_count` | 新增文件数 |
| `updated_count` | 更新文件数 |

### 5.4 错误码说明

| 场景 | 状态码或错误码 | 处理方式 |
| --- | --- | --- |
| 请求结构、操作字段或目录路径格式有误 | HTTP `422` | 按 `detail` 检查对应条目 |
| 清单未初始化、序号过期或跳号、提交编号重复用于其他内容 | HTTP `409`，沿用 `FULL_SNAPSHOT_REQUIRED`、`STALE_REVISION`、`REVISION_GAP`、`SNAPSHOT_ID_CONFLICT` | 核对首次导入结果、上次成功序号及原报文 |
| 新增时文档已存在 | HTTP `409`，`FILE_ALREADY_IN_CATALOG:<document_id>` | 核对当前清单和请求操作 |
| 新增时路径的某一级存在同名目录歧义 | HTTP `409`，`AMBIGUOUS_CATALOG_PATH:<document_id>` | 核对项目下的目录关系 |
| 更新时文档不在指定项目中，或旧版不匹配 | HTTP `409`，沿用 `FILE_NOT_IN_CATALOG:<document_id>`、`FILE_VERSION_CONFLICT:<document_id>` | 核对项目、文档及已生效版本 |
| 旧版仍在派发、已有加工记录或派发结果待确认 | HTTP `409`，沿用 `OLD_DISPATCH_ACTIVE:<document_id>`、`OLD_VERSION_STARTED:<document_id>`、`OLD_DISPATCH_UNCONFIRMED:<document_id>` | 处理旧任务或保留旧版，再查询状态 |
| 加工状态单项无法确认 | HTTP `200`，该项 `status: null`，沿用第 3.2 节的单项错误码 | 实际上传名缺失按 `HISTORY_INCOMPLETE` 处理，同批其他项照常返回 |

### 5.5 调用示例

先查询 `D001` 的 V1，实际派发名可能是 `CMGT0063_VV_GTHB010X7NI903.txt`。请求使用文档及版本 ID，产报内部读取实际上传名。

```bash
curl -X POST 'http://report-server:8088/api/v1/integrations/pdm/processing-status' \
  -H 'Content-Type: application/json' \
  --data '{"files":[{"document_id":"D001","old_version_id":"VER-001"}]}'
```

```json
{
  "success": true,
  "data": [{"document_id": "D001", "old_version_id": "VER-001", "status": 0}],
  "request_id": "req-pdm-status-001"
}
```

假设首次清单序号为 `1`，且已确认 `D001` 的 V1 可以换版，本次新增 `D002` 并把 `D001` 更新到 V2。

```bash
curl -X PATCH 'http://report-server:8088/api/v1/integrations/pdm/files' \
  -H 'Content-Type: application/json' \
  --data '{
    "request_id": "pdm-update-002",
    "revision": 2,
    "files": [
      {
        "operation": "create",
        "project_id": "P001",
        "document_id": "D002",
        "document_no": "Z410S080A002.gen",
        "catalog_path": "船体/410S/板材/Gen指令",
        "new_version_id": "VER-003",
        "version": "V1",
        "file_path": "P001/410S/GEN/Z410S080A002_V1.gen"
      },
      {
        "operation": "update",
        "project_id": "P001",
        "document_id": "D001",
        "old_version_id": "VER-001",
        "new_version_id": "VER-002",
        "version": "V2",
        "file_path": "P001/410S/GEN/Z410S080A001_V2.gen"
      }
    ]
  }'
```

```json
{
  "success": true,
  "data": {
    "request_id": "pdm-update-002",
    "revision": 2,
    "created_count": 1,
    "updated_count": 1
  },
  "request_id": "req-pdm-update-002"
}
```
