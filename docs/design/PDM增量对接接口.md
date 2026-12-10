# PDM 增量对接接口（设计稿）

## 1. 查询旧版加工状态

### 1.1 接口定义

```http
POST /api/v1/integrations/pdm/processing-status
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `files` | object[] | 是 | 每批 1～100 项 |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].old_version_id` | string | 是 | 要查询的旧版 ID |

产报按文档和版本查找派发记录，用实际上传名查询魔盒。同一版本派发多次时，按 `3 > 2 > 1 > 0` 归并。查询失败可能影响结果时返回 `null`，已确认加工完成时返回 `3`。

### 1.2 响应说明

HTTP `200`。响应按请求顺序逐项返回 `document_id`、`old_version_id` 和 `status`。`status` 为 `null` 时附带 `error`。

| `status` | 含义 | PDM 处理方式 |
| --- | --- | --- |
| `0` | 未查到该版本的派发记录 | 可以换版 |
| `1` | 已派发，有效查询范围内未找到开切记录 | 确认撤销后重新查询 |
| `2` | 正在加工 | 保留旧版 |
| `3` | 加工已结束 | 保留旧版 |
| `null` | 无法确定 | 根据 `error` 核对后再决定 |

```json
{
  "success": true,
  "data": [
    {"document_id": "D001", "old_version_id": "VER-001", "status": 0},
    {"document_id": "D003", "old_version_id": "VER-004", "status": null, "error": "HISTORY_INCOMPLETE"}
  ],
  "request_id": "req-pdm-status-001"
}
```

### 1.3 错误码说明

| 错误码 | 处理方式 |
| --- | --- |
| HTTP `422` | 根据 `detail` 修正请求参数 |
| `HISTORY_INCOMPLETE` | 核对实际上传名和魔盒历史 |
| `DISPATCH_UNCONFIRMED`、`AMBIGUOUS_MATCH` | 核对派发结果或加工记录归属 |
| `MAGIC_BOX_TIMEOUT`、`MAGIC_BOX_UNAVAILABLE` | 魔盒恢复后重新查询 |

### 1.4 调用示例

```bash
curl 'http://report-server:8088/api/v1/integrations/pdm/processing-status' \
  -H 'Content-Type: application/json' \
  --data '{
    "files": [
      {"document_id": "D001", "old_version_id": "VER-001"},
      {"document_id": "D003", "old_version_id": "VER-004"}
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
| `revision` | integer | 是 | 当前生效序号加一 |
| `files` | object[] | 是 | 每批 1～100 项，同一文档只能出现一次 |
| `files[].operation` | string | 是 | `create` 新增文件，`update` 更新版本 |
| `files[].project_id` | string | 是 | 已入库的项目 ID |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | 新增必填 | 原文件名，含扩展名 |
| `files[].catalog_path` | string | 新增必填 | 从项目下可见的第一级目录开始，例如 `船体/410S/板材/Gen指令` |
| `files[].old_version_id` | string | 更新必填 | 产报清单当前生效的版本 ID |
| `files[].new_version_id` | string | 是 | 本次新增或换版后的版本 ID |
| `files[].version` | string / null | 否 | 展示版本号，例如 `V2` |
| `files[].file_path` | string | 是 | 新版本的 FO 文件相对路径 |

- `create` 按路径复用已有目录，逐级创建缺失目录。目录名里的 `/` 和 `%` 分别写成 `%2F` 和 `%25`。
- `update` 提交前先查旧版加工状态。产报核对当前版本及旧版派发状态后更新版本，沿用原文件名和目录。
- 一批可混合新增和更新，任一项冲突则整批回滚。超时用原 `request_id`、原 `revision` 和原报文重试；已生效的请求返回原业务回执。

### 2.2 响应说明

HTTP `200` 表示整批成功。回执返回 PDM 的批次编号、本次生效的序号、新增数和更新数。外层 `request_id` 是产报请求追踪号。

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

### 2.3 错误码说明

HTTP `422` 表示请求校验失败。HTTP `409` 表示提交冲突，具体原因见 `detail`，例如 `{"detail":"FILE_VERSION_CONFLICT:D001"}`。

| `detail` | 含义 |
| --- | --- |
| `FULL_SNAPSHOT_REQUIRED` | 清单尚未初始化 |
| `STALE_REVISION`、`REVISION_GAP` | 序号过期或跳号 |
| `SNAPSHOT_ID_CONFLICT` | 批次编号已用于其他内容 |
| `FILE_ALREADY_IN_CATALOG:<document_id>` | 要新增的文档已存在 |
| `AMBIGUOUS_CATALOG_PATH:<document_id>` | 同一父目录下存在同名目录 |
| `FILE_NOT_IN_CATALOG:<document_id>` | 要更新的文档不在指定项目下 |
| `FILE_VERSION_CONFLICT:<document_id>` | 传入的旧版 ID 与当前清单不符 |
| `OLD_DISPATCH_ACTIVE:<document_id>`、`OLD_VERSION_STARTED:<document_id>`、`OLD_DISPATCH_UNCONFIRMED:<document_id>` | 旧版还在派发、已开切或结果待确认 |

### 2.4 调用示例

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
        "file_path": "P001/410S/GEN/Z410S080A002_V1.gen"
      },
      {
        "operation": "update",
        "project_id": "P001",
        "document_id": "D001",
        "old_version_id": "VER-001",
        "new_version_id": "VER-002",
        "file_path": "P001/410S/GEN/Z410S080A001_V2.gen"
      }
    ]
  }'
```
