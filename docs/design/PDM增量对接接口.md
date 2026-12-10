# PDM 增量对接接口（设计稿）

## 1. 查询旧版加工状态

### 1.1 接口定义

```http
POST /api/v1/integrations/pdm/processing-status
```

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `file_names` | string[] | 是 | 每批 1～100 个旧版的完整派发文件名。每项最多 255 字符，带扩展名，不能带目录、首尾空格或控制字符 |

传旧版的完整派发文件名。没有分段号时，文件名为 `船号_版本号_原文件名`。匹配忽略大小写，同名派发多次时按 `3 > 2 > 1 > 0` 归并。查询失败可能影响结果时返回 `null`，已确认加工完成时返回 `3`。

### 1.2 响应说明

HTTP `200`。响应按请求顺序逐项返回 `file_name` 和 `status`。`status` 为 `null` 时附带 `error`。

| `status` | 含义 | PDM 处理方式 |
| --- | --- | --- |
| `0` | 未查到该文件名的派发记录 | 确认查的是旧版完整派发名后，可以换版 |
| `1` | 已派发，有效查询范围内未找到开切记录 | 确认撤销后再查是否有开切记录 |
| `2` | 正在加工 | 保留旧版 |
| `3` | 加工已结束 | 保留旧版 |
| `null` | 无法确定 | 根据 `error` 核对后再决定 |

```json
{
  "success": true,
  "data": [
    {"file_name": "CMGT0063_410S_V_Z410S080A001.gen", "status": 0}
  ]
}
```

### 1.3 调用示例

```bash
curl 'http://report-server:8088/api/v1/integrations/pdm/processing-status' \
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
| `revision` | integer | 是 | 首次用初始清单序号加一，之后用上次成功回执的序号加一 |
| `files` | object[] | 是 | 每批 1～100 项，同一文档只能出现一次 |
| `files[].operation` | string | 是 | `create` 新增文件，`update` 更新版本 |
| `files[].project_id` | string | 是 | 已入库的项目 ID |
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | 新增必填 | 原文件名，含扩展名 |
| `files[].catalog_path` | string | 新增必填 | 从项目下可见的第一级目录开始，例如 `船体/410S/板材/Gen指令` |
| `files[].old_version_id` | string | 更新必填 | 产报清单当前生效的版本 ID |
| `files[].new_version_id` | string | 是 | 本次新增或换版后的版本 ID |
| `files[].version` | string / null | 否 | 新版本在 PDM 中的展示值，例如 `V` 或 `V1`。省略时，派发命名使用版本 ID |
| `files[].file_path` | string | 是 | PDM 中与 `new_version_id` 对应的实际 FO 相对路径 |

- `create` 传原文件名和目录路径，省略 `old_version_id`。产报先按 `/` 分层，再解码目录名里的 `%2F`（斜杠）和 `%25`（百分号），逐级复用或创建目录。
- `update` 提交前先按旧版的实际派发名查加工状态。产报核对旧版 ID 和派发状态后更新版本。请求省略原文件名和目录路径，沿用清单中的值。
- 一批可混合新增和更新，任一项冲突则整批回滚。超时用原 `request_id`、原 `revision` 和原报文重试；已生效的请求返回原业务回执。修改报文时使用新的批次编号。

### 2.2 响应说明

HTTP `200` 表示整批成功。回执返回 PDM 的批次编号、本次生效的序号、新增数和更新数。

```json
{
  "success": true,
  "data": {
    "request_id": "pdm-update-002",
    "revision": 2,
    "created_count": 1,
    "updated_count": 1
  }
}
```

### 2.3 调用示例

以下示例新增一个版本为 `V` 的文件，并将另一个文件从 `V` 更新到 `V1`。版本 ID 和 FO 路径用 PDM 的实际值替换。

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
        "new_version_id": "<新增文件的实际版本ID>",
        "version": "V",
        "file_path": "<新增文件的FO相对路径>"
      },
      {
        "operation": "update",
        "project_id": "P001",
        "document_id": "D001",
        "old_version_id": "<V对应的实际版本ID>",
        "new_version_id": "<V1对应的实际版本ID>",
        "version": "V1",
        "file_path": "<V1对应的FO相对路径>"
      }
    ]
  }'
```
