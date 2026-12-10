# PDM 增量对接接口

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

文件已派发时传实际使用的完整文件名，尚未派发时按上述规则生成完整文件名。匹配忽略大小写，同名派发多次时按 `3 > 2 > 1 > 0` 归并。查询失败可能影响结果时返回 `null`，已确认加工完成时返回 `3`。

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

### 1.3 调用示例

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
| `files[].document_id` | string | 是 | PDM 文档 ID |
| `files[].document_no` | string | 新增必填 | 原文件名，含扩展名 |
| `files[].catalog_path` | string | 新增必填 | 从项目下可见的第一级目录开始，例如 `船体/410S/板材/Gen指令` |
| `files[].old_version_id` | string | 更新必填 | 文件当前生效的版本 ID |
| `files[].new_version_id` | string | 是 | 本次新增或换版后的版本 ID |
| `files[].version` | string / null | 否 | 新版本在 PDM 中的展示值，例如 `V` 或 `V1` |
| `files[].file_path` | string | 是 | PDM 中与 `new_version_id` 对应的实际 FO 相对路径 |
| `files[].pbs_info` | string / null | 否 | 中间产品 |
| `files[].operator` | string / null | 否 | 操作人 |
| `files[].operator_job_no` | string / null | 否 | 操作人工号，使用字符串保留前导零 |
| `files[].operate_time` | string / null | 否 | 操作时间，例如 `2026-11-12T16:09:22` |

- `create` 仅用于尚未同步的文档。传原文件名和目录路径，省略 `old_version_id`。新项目按项目 ID 读取 PDM 项目资料。目录层级用 `/` 分隔，缺失的目录会创建。
- `update` 仅用于已有文档，`old_version_id` 必须与当前生效的版本 ID 一致，并通过当前版本的派发状态校验。请求省略原文件名和目录路径，更新时沿用原值。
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

### 2.3 调用示例

以下示例新增一个版本为 `V` 的文件，并将另一个文件从 `V` 更新到 `V1`。版本 ID 和 FO 路径用 PDM 的实际值替换。

```bash
curl -X PATCH 'http://api.example.com/api/v1/integrations/pdm/files' \
  -H 'Content-Type: application/json' \
  --data '{
    "request_id": "pdm-update-002",
    "files": [
      {
        "operation": "create",
        "project_id": "P001",
        "document_id": "D002",
        "document_no": "Z410S080A002.gen",
        "catalog_path": "船体/410S/板材/Gen指令",
        "new_version_id": "<新增文件的实际版本ID>",
        "version": "V",
        "file_path": "<新增文件的FO相对路径>",
        "pbs_info": "410S",
        "operator": "李平",
        "operator_job_no": "00125",
        "operate_time": "2026-11-12T16:09:22"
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
