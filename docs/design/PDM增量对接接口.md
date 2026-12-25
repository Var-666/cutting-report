# PDM 文件清单与加工状态接口

## 概述

系统首次从 PDM SQL Server 导入文件清单。清单发布后，使用[文件接口](#2-新增文件与更新版本)批量新增文件或更新版本。使用[加工状态接口](#1-查询文件加工状态)按完整派发文件名查询结果。调用示例中的域名需替换为实际服务地址。

### 首次导入清单

启用 PDM SQL Server 且 PostgreSQL 尚无生效清单时，Web 在 Scheduler、Consumer 和 Automation 就绪后启动后台导入。默认清单模式下，派发需等待首次导入成功。管理员可在对接期间启用[派发直查数据库](../deployment/配置参考.md#文件派发数据来源)，直接只读查询 SQL Server。清单发布后不再执行首次导入，直查模式仍由管理员手动关闭。

| 数据 | 来源表 |
| --- | --- |
| 项目、船号、状态 | `dbo.BasicConfig_ProjectInfo` |
| 项目目录、父级、分类、排序 | `dbo.PDM_NCDocumentCatalog` |
| 文件名、目录、当前版本 | `dbo.PDM_DesignDocumentInfo` |
| 版本显示值 | `dbo.JDDR_PDM_NCDocumentVersion_Data` |
| 当前版本的 FO 相对路径和物理文件信息 | `dbo.PDM_DocumentFileInfo` |

导入要求文件具有文档名、当前版本 ID 和 FO 路径记录。物理文件按文档 ID 和版本 ID 匹配。同一版本有多条记录时，按 `VersionNo` 降序、`FilePath` 升序、`ID` 升序排序，取第一条。

路径格式异常的文件仍保留清单记录，不影响其他文件导入。系统只保存目录、版本和文件元数据，派发时才从 FO 获取文件内容。

### 检查导入结果

系统逐行写入文件清单，在同一事务中发布项目、目录和文件。通过[应用日志](../deployment/配置参考.md#应用日志与巡检)确认导入状态。

| 日志事件 | 结果 |
| --- | --- |
| `PDM_CATALOG_IMPORT_STARTED` | 导入开始，派发仍使用原数据源 |
| `PDM_CATALOG_IMPORT_COMPLETED` | 清单已发布，清单模式可用。后续启动复用该清单 |
| `PDM_CATALOG_IMPORT_FAILED` | 导入失败。若导入期间配置修订号变化，事务回滚，后续 Web 启动时可再次尝试 |

## 1. 查询文件加工状态

### 1.1 接口定义

```http
POST /api/v1/integrations/pdm/processing-status
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `file_names` | string[] | 是 | 每批 1～100 个待查询文件的完整派发文件名。每项最多 255 字符，带扩展名，不能带目录、首尾空格或控制字符 |

**派发文件名格式**

- 有分段号时为 `船号_分段号_版本号_原文件名`。
- 无分段号时为 `船号_版本号_原文件名`。船号为空时也省略该段。各段之间用一个下划线连接。

`CMGT0063_410S_V_Z410S080A001.gen` 各部分的取值如下。

| 组成 | 示例 | 取值 |
| --- | --- | --- |
| 船号 | `CMGT0063` | PDM 项目的船号 `ShipNo` |
| 分段号 | `410S` | 该文件实际派发时使用的分段号，本例从 `Z410S080A001.gen` 识别为 `410S` |
| 版本号 | `V` | 待查询文件的展示版本号，统一以大写 `V` 开头，例如 `V` 或 `V1`。展示版本号为空时使用版本 ID |
| 原文件名 | `Z410S080A001.gen` | PDM 的原文件名 `DocumentNo`，保留扩展名 |

文件已派发时传实际使用的完整文件名，尚未派发时按上述规则生成完整文件名。匹配忽略大小写，同名派发多次时按 `3 > 2 > 1 > 0` 归并。收到加工完成通知后返回 `3`。其他查询失败可能影响结果时返回 `null`。

### 1.2 响应说明

HTTP `200`。响应按请求顺序逐项返回 `file_name` 和 `status`。`status` 为 `null` 时附带 `error`。请求失败时返回 `detail` 说明原因。

| `status` | 含义 |
| --- | --- |
| `0` | 未查到该文件名的派发记录 |
| `1` | 已派发，有效查询范围内未找到开切记录 |
| `2` | 正在加工 |
| `3` | 加工已结束 |
| `null` | 无法确定 |

```json
{
  "success": true,
  "data": [
    {"file_name": "CMGT0063_410S_V_Z410S080A001.gen", "status": 0}
  ]
}
```

### 1.3 错误码说明

HTTP `422` 表示请求格式或文件名不合规，按 `detail` 指出的字段修正后重试。单项状态为 `null` 时查看对应的 `error`，不能按未派发处理。

### 1.4 调用示例

```bash
curl 'http://api.example.com/api/v1/integrations/pdm/processing-status' \
  -H 'Content-Type: application/json' \
  --data '{
    "file_names": [
      "CMGT0063_410S_V_Z410S080A001.gen"
    ]
  }'
```

---

## 2. 新增文件与更新版本

### 2.1 接口定义

```http
PATCH /api/v1/integrations/pdm/files
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `request_id` | string | 是 | PDM 批次唯一编号 |
| `files` | object[] | 是 | 每批 1～100 项，同一文档只能出现一次 |
| `files[].operation` | string | 是 | `create` 新增文件，`update` 更新版本 |
| `files[].project_id` | string | 是 | PDM 项目 ID，新项目也可直接传入 |
| `files[].ship_no` | string / null | 新增必填 | PDM 项目的船号 `ShipNo`，无船号传 `null` |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | 新增必填 | 原文件名，含扩展名 |
| `files[].catalog_path` | string | 新增必填 | 以 `/` 分隔，第一段是项目名，后面可有 1～10 层目录。每段最多 512 字符，例如 `25000-9SS/船体/101C/板材/Gen指令` |
| `files[].old_version_id` | string | 更新必填 | 文件当前生效的版本 ID |
| `files[].new_version_id` | string | 是 | 本次新增或换版后的版本 ID。换版时须与 `old_version_id` 不同 |
| `files[].version` | string / null | 否 | 新版本在 PDM 中的展示值，例如 `V` 或 `V1` |
| `files[].file_path` | string | 是 | PDM 中与 `new_version_id` 对应的实际 FO 相对路径 |
| `files[].pbs_info` | string / null | 否 | 中间产品 |
| `files[].operator` | string / null | 否 | 操作人 |
| `files[].operator_job_no` | string / null | 否 | 操作人工号，使用字符串保留前导零 |
| `files[].operate_time` | string / null | 否 | 操作时间，例如 `2026-11-12T16:09:22` |

- `create` 用于新增文档。项目按 `project_id` 识别。新项目使用路径第一段作为项目名，使用 `ship_no` 作为船号，同时创建路径中缺失的目录。已有项目沿用已保存的项目名和船号。批内同一项目的项目名和船号须一致。
- `update` 仅用于已有文档，`old_version_id` 必须与当前生效的版本 ID 一致，并通过当前版本的派发状态校验。请求省略船号、原文件名和目录路径，更新时沿用原值。
- 更新时，省略上述四个可选字段则保留对应的已有值，传 `null` 则清空对应值。
- 一批可混合新增和更新，任一项冲突则整批回滚。

### 2.2 响应说明

HTTP `200` 表示整批成功。回执返回 PDM 的批次编号、新增数和更新数。提交失败时返回 `detail` 说明原因。

```json
{
  "success": true,
  "data": {
    "request_id": "pdm-update-002",
    "created_count": 1,
    "updated_count": 1
  }
}
```

### 2.3 错误码说明

| HTTP | 响应示例 | 处理建议 |
| --- | --- | --- |
| 409 | `{"detail":"FULL_SNAPSHOT_REQUIRED"}` | 核对首次导入是否已发布 |
| 409 | `{"detail":"FILE_VERSION_CONFLICT:123"}` | 核对当前版本和派发状态后再决定是否提交整批 |
| 422 | `{"detail":"files[1].document_id: duplicate document ID"}` | 去除批内重复文档。参数格式错误时按 `detail` 中的字段位置修正 |

### 2.4 调用示例

以下示例新增一个版本为 `V` 的文件，并将另一个文件从 `V` 更新到 `V1`。项目 ID、版本 ID 和 FO 路径用 PDM 的实际值替换。

```bash
curl -X PATCH 'http://api.example.com/api/v1/integrations/pdm/files' \
  -H 'Content-Type: application/json' \
  --data '{
    "request_id": "pdm-update-002",
    "files": [
      {
        "operation": "create",
        "project_id": "<25000-9SS 在 PDM 里的实际项目 ID>",
        "ship_no": "CMYZ0189",
        "document_id": "D002",
        "document_no": "Z101C080A002.gen",
        "catalog_path": "25000-9SS/船体/101C/板材/Gen指令",
        "new_version_id": "<新增文件的实际版本ID>",
        "version": "V",
        "file_path": "<新增文件的FO相对路径>",
        "pbs_info": "101C",
        "operator": "李平",
        "operator_job_no": "00125",
        "operate_time": "2026-11-12T16:09:22"
      },
      {
        "operation": "update",
        "project_id": "<25000-9SS 在 PDM 里的实际项目 ID>",
        "document_id": "D001",
        "old_version_id": "<V对应的实际版本ID>",
        "new_version_id": "<V1对应的实际版本ID>",
        "version": "V1",
        "file_path": "<V1对应的FO相对路径>"
      }
    ]
  }'
```
