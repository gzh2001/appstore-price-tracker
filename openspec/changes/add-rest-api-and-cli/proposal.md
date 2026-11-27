## Why

核心链路和任务执行服务就位后，前端、CLI 和外部系统需要一个稳定的 HTTP 入口。接口契约已由需求文档 §7 完整给出，本变更按契约实现 REST API，并让 CLI 复用同一套接口，避免出现第二套价格与汇率逻辑（§9）。

## What Changes

- REST API（FR-09、需求文档 §7）：`/api/v1` 下 20 个接口，覆盖地区与币种查询，任务的创建、列表、详情、地区明细、取消、重试，结果读取（商品分组、单商品比价、地区矩阵、未匹配商品），换算、导出、应用信息、汇率查询，商品分组的读取与更新（`GET`、`PUT /api/v1/apps/{app_id}/mappings`，提前到 P0），以及 `/healthz` 和 `/readyz`。
- 接口约定（§7.1、§7.6）：App ID、金额、汇率等以字符串序列化；缺失用 `null` 不用 `0`；分页默认 20 条、最大 200 条；排序字段采用白名单；统一错误信封与 HTTP 状态码；上游单地区失败不导致接口返回 500。
- 任务提交（§7.3）：`region_mode` 为 `selected` 或 `all`；队列已满或地区容量不足时返回 429 和 `Retry-After`，不返回虚假 task_id；幂等键重复提交返回已存在任务。
- 换算版本（§7.5）：`POST /tasks/{task_id}/conversions` 基于已有价格建立新的目标货币换算结果，返回独立的 `result_version`，后续比价、矩阵和导出可按该版本读取。
- 导出（§9）：JSON 与 CSV；CSV 对以 `=`、`+`、`-`、`@` 开头的外部文本做公式注入防护；默认包含不可用地区。
- CLI（FR-10、§9）：`appstore-price scan`，支持指定地区或全部启用地区、按商品名筛选、按价格排序、输出 JSON 或 CSV；JSON 模式下标准输出只有 JSON；退出码 0、1、2、3、4。
- 性能（NFR-02）：本地测试环境下，任务提交与进度接口的 P95 不超过 500 毫秒。

CLI 只做 API 客户端模式，不提供独立运行模式。需求文档 §9 要求两种模式至少实现一种；FR-17 禁止用独立进程绕开共享限速，独立模式意味着再维护一套执行器。因此 CLI 排在任务 API 之后，而不是 §13 中 M1 的位置。

## Capabilities

### New Capabilities

- `rest-api`: 查询、进度、比价结果、商品分组与导出的 HTTP 接口契约。
- `cli`: 命令行查询、筛选与 JSON/CSV 输出。

### Modified Capabilities

无。

## Impact

- 负责 `backend/src/appstore_tracker/api/`、`cli.py` 和应用入口；新增依赖 Typer（进度用一行文本写到标准错误，不需要 Rich）；在 `backend/pyproject.toml` 注册 `appstore-price` 命令（`scan` 与 `serve`）。
- 前置变更为 [add-crawl-task-executor](../add-crawl-task-executor/proposal.md)，须先归档。
- 验收对应 AC-02、03、15、18、19、23、26、35 的 API 与 CSV 部分，AC-24 中人工分组修改的部分，以及 NFR-02。
- 需求文档缺口（已在设计里定下处理办法）：
  - FR-17 要求管理员可查看运行指标，但 §7.2 没有对应接口 → 新增 `GET /api/v1/metrics`。
  - §5.10 要求提供“重新检查不可用地区”操作，§7.2 只有 `/retry` → 新增 `POST /api/v1/tasks/{task_id}/recheck`。
  - AC-24 要求“重算与修改生成独立版本”，但没有不重新抓取的重新归并入口 → 新增 `POST /api/v1/tasks/{task_id}/recompare`。
