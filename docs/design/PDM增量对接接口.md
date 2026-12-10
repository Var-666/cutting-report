# PDM 增量对接接口文档

> 设计稿，接口待实现。现行契约见 [PDM 对接接口](PDM对接接口.md)。

## 1. 概述

PDM 通过这两个接口在产报系统中新增文件、查询旧版加工状态和更新已有文件的版本。首次全量清单由产报从 PDM SQL Server 只读导入，双方以导入后生效的版本清单及 `revision` 为增量起点。

| 项目 | 说明 |
| --- | --- |
| 接口名称 | 查询旧版加工状态、新增文件与更新版本 |
| 协议 | HTTP `POST` / `PATCH` |
| 数据格式 | UTF-8 JSON |
| 接口前缀 | `/api/v1/integrations/pdm` |
| 服务地址 | 现场产报服务地址，调用示例使用 `http://report-server:8088` |
| 批量上限 | 每个请求 1～100 条文件记录 |

新增文件可直接提交 `create`。换版要先查询旧版加工状态，确认可替换后提交 `update`。

---

## 2. 接口定义

### 2.1 查询旧版加工状态

```http
POST /api/v1/integrations/pdm/processing-status
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `files` | object[] | 是 | 待查询文件列表，每批 1～100 项 |
| `files[].document_id` | string | 是 | PDM 文档 ID，对应 `PDM_DesignDocumentInfo.ID` |
| `files[].old_version_id` | string | 是 | 待查询的旧版数据库 ID |

产报用文档 ID 和旧版 ID 查找真实派发记录，按每次派发保存的实际上传名、机床和派发时间查询魔盒。无分段和旧版 `VV` 命名的任务均使用当时的上传名。同一版本派发多次时，按 `3 > 2 > 1 > 0` 归并。查询失败可能改变结果时返回 `null`；已经确认有一次加工完成时返回 `3`。

**请求示例**

```json
{
  "files": [
    {"document_id": "D001", "old_version_id": "VER-001"}
  ]
}
```

### 2.2 新增文件与更新版本

```http
PATCH /api/v1/integrations/pdm/files
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `request_id` | string | 是 | PDM 为本次提交分配的唯一编号 |
| `revision` | integer | 是 | 当前已生效的清单序号加一 |
| `files` | object[] | 是 | 每批 1～100 项，同一文档只能出现一次 |
| `files[].operation` | string | 是 | `create` 新增文件，`update` 更新已有文件版本 |
| `files[].project_id` | string | 是 | PDM 项目 ID，项目须已在产报清单中 |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | 新增必填 | 原文件名，含扩展名 |
| `files[].catalog_path` | string | 新增必填 | 相对于项目根的目录路径，例如 `船体/410S/板材/Gen指令` |
| `files[].old_version_id` | string | 更新必填 | 产报清单当前生效的版本 ID，与查询加工状态时传入的值一致 |
| `files[].new_version_id` | string | 是 | 新增或更新后生效的版本 ID |
| `files[].version` | string / null | 否 | 展示版本号，例如 `V2` |
| `files[].file_path` | string | 是 | 新版本对应的 FO 文件相对路径 |

- **新增文件。** 产报按 `catalog_path` 逐级查找目录，复用已有目录并创建缺失目录。路径从项目在派发页可见的第一层目录开始。首次导入时被页面隐藏的项目同名根节点由产报处理。路径中的实际 `/` 写成 `%2F`，实际 `%` 写成 `%25`；产报先按 `/` 分层，再解码目录名。目录 ID 由产报维护。文档已存在或同一父目录下有同名歧义时返回冲突。
- **更新版本。** 产报校验文档归属、当前版本 ID 和本地派发状态，再更新版本及 FO 路径。文件名和目录沿用当前清单。
- **整批提交。** 一批可混合新增和更新。目录创建、文件修改和清单序号在同一事务中提交。任一项冲突时整批回滚。请求超时使用原编号、原序号和原报文重试；已生效的请求返回同一业务回执。报文有变化时分配新编号。

**请求示例**

以下请求假设当前生效的清单序号是 `1`，且 `D001` 的旧版已经确认可以替换。

```json
{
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
}
```

---

## 3. 响应说明

### 3.1 加工状态查询成功

- HTTP 状态码 `200`
- `data` 的顺序和数量与 `files` 一致。

```json
{
  "success": true,
  "data": [
    {"document_id": "D001", "old_version_id": "VER-001", "status": 0}
  ],
  "request_id": "req-pdm-status-001"
}
```

**响应字段说明**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` | boolean | 请求处理成功时为 `true` |
| `data` | object[] | 每个文件版本的查询结果 |
| `data[].document_id` | string | 原请求中的文档 ID |
| `data[].old_version_id` | string | 原请求中的旧版 ID |
| `data[].status` | integer / null | 文件加工状态，见下表 |
| `data[].error` | string | 仅在 `status` 为 `null` 时返回 |
| `request_id` | string | 产报请求追踪号 |

| 状态 | 含义 | PDM 处理方式 |
| --- | --- | --- |
| `0` | 查不到该文档与版本的派发记录 | 可以提交新版 |
| `1` | 已派发，在有效查询范围内未找到开切记录 | 确认撤销后重新查询 |
| `2` | 正在加工 | 保留旧版 |
| `3` | 加工已结束 | 保留旧版 |
| `null` | 无法确定 | 根据该项 `error` 核实后再决定 |

### 3.2 部分加工状态无法确定

- HTTP 状态码 `200`
- 无法确定的文件返回 `status: null` 和原因，同批其他文件各自返回结果。

```json
{
  "success": true,
  "data": [
    {
      "document_id": "D001",
      "old_version_id": "VER-001",
      "status": null,
      "error": "HISTORY_INCOMPLETE"
    }
  ],
  "request_id": "req-pdm-status-002"
}
```

### 3.3 增量提交成功

- HTTP 状态码 `200`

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

**业务回执字段说明**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data.request_id` | string | PDM 提交的批次编号 |
| `data.revision` | integer | 本次生效的清单序号 |
| `data.created_count` | integer | 本批新增文件数 |
| `data.updated_count` | integer | 本批更新文件数 |

### 3.4 请求数据错误

- HTTP 状态码 `422`
- `detail` 返回校验详情。以下示例缺少第一项的 `operation`。

```json
{
  "detail": [
    {"loc": ["body", "files", 0, "operation"], "msg": "Field required", "type": "missing"}
  ]
}
```

### 3.5 提交冲突

- HTTP 状态码 `409`
- `detail` 返回冲突代码，涉及单个文档时附文档 ID。

```json
{
  "detail": "FILE_VERSION_CONFLICT:D001"
}
```

---

## 4. 错误码说明

| HTTP 状态码 | 含义 | 处理建议 |
| --- | --- | --- |
| `200` | 请求处理完成 | 查询按每条状态决定是否换版，写入记录返回的生效序号 |
| `422` | 参数或数据格式有误 | 按 `detail` 检查操作、必填项和目录路径 |
| `409` | 清单、目录或派发状态冲突 | 按下表核对后再提交 |

| 冲突或单项错误 | 含义 | 处理建议 |
| --- | --- | --- |
| `FULL_SNAPSHOT_REQUIRED` | 产报尚无已发布清单 | 核对首次导入结果 |
| `STALE_REVISION`、`REVISION_GAP` | 序号过期或跳号 | 核对最后一批成功的序号 |
| `SNAPSHOT_ID_CONFLICT` | 批次编号已用于其他内容 | 核对原报文与编号 |
| `FILE_ALREADY_IN_CATALOG:<document_id>` | 新增的文档已存在 | 核对是否应提交更新 |
| `AMBIGUOUS_CATALOG_PATH:<document_id>` | 路径遇到同名目录，无法唯一定位 | 核对项目中的对应目录 |
| `FILE_NOT_IN_CATALOG:<document_id>`、`FILE_VERSION_CONFLICT:<document_id>` | 更新的文档或旧版不匹配 | 核对项目、文档和当前生效版本 |
| `OLD_DISPATCH_ACTIVE:<document_id>`、`OLD_VERSION_STARTED:<document_id>`、`OLD_DISPATCH_UNCONFIRMED:<document_id>` | 旧版仍在派发、已开切或派发结果待确认 | 处理旧任务或保留旧版，再查询状态 |
| `HISTORY_INCOMPLETE` | 实际上传名缺失，或加工历史不足 | 核对派发记录和魔盒历史 |
| `DISPATCH_UNCONFIRMED`、`MAGIC_BOX_TIMEOUT`、`MAGIC_BOX_UNAVAILABLE`、`AMBIGUOUS_MATCH` | 派发待确认、魔盒查询失败或加工记录归属不明 | 核对结果后重查该文件 |

---

## 5. 调用示例

### 5.1 Shell / curl

```bash
PDM_BASE_URL='http://report-server:8088/api/v1/integrations/pdm'

curl -sS "${PDM_BASE_URL}/processing-status" \
  -H 'Content-Type: application/json' \
  --data '{"files":[{"document_id":"D001","old_version_id":"VER-001"}]}'

# 确认旧版可替换后，把第 2.2 节的请求体保存为 pdm-files.json。
curl -sS -X PATCH "${PDM_BASE_URL}/files" \
  -H 'Content-Type: application/json' \
  --data-binary @pdm-files.json
```

### 5.2 Python

```python
import requests

base_url = "http://report-server:8088/api/v1/integrations/pdm"
response = requests.post(
    f"{base_url}/processing-status",
    json={"files": [{"document_id": "D001", "old_version_id": "VER-001"}]},
    timeout=30,
)
response.raise_for_status()
print(response.json()["data"])
```

### 5.3 增量调用顺序

1. 新文件直接提交 `create`。换版先查旧版，确认可替换后提交 `update`。
2. 收到成功回执后记录 `data.revision`，下一批使用该序号加一。
3. 超时使用原编号、原序号和原报文重试。收到冲突时先按 `detail` 核对。

---

## 6. 部署信息

| 项目 | 说明 |
| --- | --- |
| 首次全量导入 | 产报从现有 PDM SQL Server 只读提取，沿用 [现有全量发布流程](PDM对接接口.md#21-全量推送) |
| 首次发布后 | 派发页面从 PostgreSQL 读取清单，文件内容仍按 FO 路径获取 |
| 联调顺序 | 先验证新版查询、新增及换版接口，再发布首次全量清单 |

---

## 7. 安全说明

- 接口供 PDM 与产报服务器在内网调用，沿用现场的入口访问控制。
- 加工状态查询只读取派发记录和魔盒历史。增量提交写入产报 PostgreSQL 清单。
