# HTTP 接口契约与类型生成

FastAPI 和 Pydantic 定义 HTTP 契约。前端通过 OpenAPI 生成 TypeScript 类型。开发环境可查看[本地 API 文档](http://127.0.0.1:8000/api/docs)。生产环境关闭此入口。

## 请求与响应模型

业务模型放在对应模块的 `contracts.py` 中。共享模型放在 `backend/app/models/` 中。

| 场景 | 约定 |
| --- | --- |
| JSON 接口 | 声明请求模型和 `ApiEnvelope[T]`。稳定字段使用具体类型，动态诊断字段可以保留 JSON 类型 |
| 分页 | 复用 `Items` 或 `Page`。焊接接口的分页字段位于 `query` 中 |
| 既有响应 | 保留数字和 `Decimal`、日期、空值、字段缺省、附加字段及各状态分支 |
| 文件下载 | 声明实际 MIME 类型并返回文件响应 |

只补充既有接口的契约描述时，使用 `responses` 指定状态码和响应模型，保留 `response_model=None`。启用运行时响应校验前，先用实际 HTTP 响应或服务返回值验证序列化结果。

## 前端类型

`@hey-api/openapi-ts` 写入 `frontend/src/api/generated/`。不要手改生成文件。

- `request<T>()` 已解包 `data`，`T` 表示业务数据类型。只写字段使用 `*Writable` 类型。
- 分别声明创建报表时的受理结果和完整任务详情。已有类型名可保留为别名。
- 前端从契约派生筛选草稿、地址参数和展示状态。API 适配层统一处理 Cookie、产线、设备、请求取消、重试、缓存和下载。

## 生成类型

先[安装开发依赖](../project/development.md#安装与配置)。如需指定 Python 解释器，设置 `PYTHON`。导出过程不启动应用，也不连接数据源。

1. 将需要生成类型的新路由登记到 `scripts/export_api_contracts.py`。
2. 从项目根目录生成类型。

   ```bash
   pnpm --dir frontend run api:generate
   ```

3. 更新受影响的调用方，检查生成结果和类型。

   ```bash
   pnpm --dir frontend run api:check
   pnpm --dir frontend run typecheck
   ```

`api:check` 在临时目录重新生成类型并比较差异。若存在差异，先核对后端契约和路由登记，再重新生成。用受影响的实际请求验证响应。

## 契约检查

`API contracts` 工作流使用隔离的 PostgreSQL 18 运行 `backend/tests/contracts/`，验证会话失效、角色和产线权限、导出幂等性、配置并发保存和在途操作的快照隔离。访问与配置模块均须执行，跳过、失败和错误数都必须为零。工作流还检查生成类型差异、已退役的导入路径和 Python 类型。
