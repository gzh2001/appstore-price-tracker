## Purpose

为前端、CLI 与外部系统提供查询、进度、比价结果、人工分组与导出的 HTTP 接口契约。接口只读取任务执行器与仓储层已经固定下来的事实，不直接抓取，也不另算一套价格与汇率逻辑。

## ADDED Requirements

### Requirement: 接口通用约定
接口 SHALL 位于 `/api/v1` 之下，返回 UTF-8 的 JSON，并由 OpenAPI 自动生成文档。App ID、商品 ID、任务 ID、结果版本 ID、金额与汇率 SHALL 以字符串序列化；计数与分页参数使用整数；缺失或不可计算的值 SHALL 为 `null`，不得用 `0` 代替。时间 SHALL 使用 ISO 8601 UTC 格式。

#### Scenario: 缺失值不用零代替
- **WHEN** 某地区没有折算价
- **THEN** 接口返回 `"converted_price": null`

### Requirement: 错误信封
出错时系统 SHALL 返回统一结构 `{"error": {"code", "message", "request_id", "retryable"}}`。参数无效返回 400 或 422；应用、任务或结果版本不存在返回 404；状态冲突与幂等键冲突返回 409；本服务限流或容量不足返回 429 并带 `Retry-After`；无法接受新任务返回 503。上游某地区失败 SHALL 通过地区结果与任务状态表达，不得让接口返回 500。

#### Scenario: 任务不存在
- **WHEN** 查询一个不存在的任务
- **THEN** 返回 404，错误码是 `TASK_NOT_FOUND`，并带有本次请求的 `request_id`

#### Scenario: 单地区失败不影响接口
- **WHEN** 任务里有一个地区网络错误
- **THEN** 任务详情与结果接口仍返回 200，该地区的状态是 `NETWORK_ERROR`

### Requirement: 分页与排序
列表与比价接口 SHALL 默认每页 20 条，最大 200 条，页码从 1 开始。排序字段 SHALL 采用白名单，默认按折算价升序；有效价格排在前，其余地区按状态与地区代码排在后面。非法的排序字段、页码或每页条数 SHALL 返回 422。

#### Scenario: 每页条数超限
- **WHEN** 请求 `page_size=201`
- **THEN** 返回 422，并说明每页最多 200 条

### Requirement: 地区与货币查询
系统 SHALL 提供 `GET /api/v1/storefronts` 返回已配置的地区及其启用状态、默认货币、名称与地区分组，提供 `GET /api/v1/currencies` 返回可作为目标货币的货币清单并标出默认货币。

#### Scenario: 查询地区
- **WHEN** 调用 `GET /api/v1/storefronts`
- **THEN** 返回全部已配置地区，每个带有 `country_code`、`name_zh`、`name_en`、`default_currency`、`enabled` 与 `group`（地区分组，前端的地区选择器按它分组）

### Requirement: 存活、就绪与运行指标
系统 SHALL 提供 `GET /healthz` 表示进程存活，`GET /readyz` 表示可以接受任务（迁移已完成、执行器在运行）。系统 SHALL 提供 `GET /api/v1/metrics` 返回运行中的任务数、排队任务数、Apple 在途请求数、请求启动速率、重试次数、冷却剩余时间、缓存命中与未命中次数、合并请求数。

#### Scenario: 就绪检查
- **WHEN** 服务启动完成
- **THEN** `GET /readyz` 返回 200 与 `{"ready": true}`

### Requirement: 创建任务
系统 SHALL 提供 `POST /api/v1/tasks`，请求体含 `app`（App Store 链接或数字 App ID）、`region_mode`（`selected` 或 `all`）、`regions`、`target_currency`、`force_refresh` 与可选的 `idempotency_key`。`selected` 要求地区列表非空，`all` 不接受非空地区列表。任务创建时 SHALL 固化启用地区集合，立即返回 202 与 `task_id`、`app_id`、`status`、`total_regions`、`target_currency`。

#### Scenario: 指定地区创建任务
- **WHEN** 以 `region_mode=selected`、`regions=["us","tr","jp","cn"]` 创建任务
- **THEN** 返回 202，`total_regions` 是 4，地区集合去重并按地区代码升序固化

#### Scenario: 全部启用地区
- **WHEN** 以 `region_mode=all` 创建任务
- **THEN** 任务的地区集合等于全部已启用的地区

#### Scenario: 队列已满
- **WHEN** 等待中的任务数已达上限时再提交
- **THEN** 返回 429、`Retry-After` 与错误码 `QUEUE_FULL`，不创建任务

#### Scenario: 地区容量不足
- **WHEN** 全局待处理地区数放不下这次请求
- **THEN** 返回 429、`Retry-After` 与错误码 `REGION_CAPACITY_EXCEEDED`，不创建任务

#### Scenario: 单任务地区数超限
- **WHEN** 请求的地区数超过单任务上限
- **THEN** 返回 422 与错误码 `REGION_LIMIT_EXCEEDED`

#### Scenario: 参数无效
- **WHEN** 应用不是 App Store 链接或数字 App ID，或地区未启用，或目标货币不是三位大写字母，或 `region_mode=all` 却带了地区列表
- **THEN** 返回 422，并说明具体是哪个参数

### Requirement: 创建任务的幂等控制
带同一个 `Idempotency-Key` 的重复提交 SHALL 返回已经创建的任务，不再占用队列与地区容量；同一个键但请求参数不同 SHALL 返回 409 与错误码 `IDEMPOTENCY_KEY_CONFLICT`。

#### Scenario: 重复提交
- **WHEN** 用同一个幂等键、同样的参数连续提交两次
- **THEN** 两次返回同一个 `task_id`，任务列表里只有一个任务

#### Scenario: 同键不同参数
- **WHEN** 用同一个幂等键但换了地区列表
- **THEN** 返回 409 与错误码 `IDEMPOTENCY_KEY_CONFLICT`

### Requirement: 任务列表
系统 SHALL 提供 `GET /api/v1/tasks`，按创建时间从新到旧分页返回任务，可按 `app_id` 与 `status` 筛选。

#### Scenario: 分页
- **WHEN** 不带参数调用
- **THEN** 返回第 1 页的 20 条任务与 `total`、`page`、`page_size`

### Requirement: 任务详情与进度
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}`，返回状态、阶段、地区集合、目标货币、父任务、创建与开始与结束时间、`result_status`、`queue_position`、`retry_after_seconds`、`result_available` 与进度对象。进度 SHALL 包含 `total`、`completed`、`success`、`failed`、`no_iap`、`unavailable`、`availability_unknown`、`not_listed`、`partial_parse`、`cancelled`、`pending`、`fetching`、`retry_wait`、`percent`；各终态分类互斥且之和等于 `completed`，`pending + fetching + retry_wait + completed = total`。`UNAVAILABLE` SHALL 不计入 `failed`。

#### Scenario: 进度对账
- **WHEN** 一个请求 4 个地区的任务里 2 个成功、1 个确认不可用、1 个在抓取
- **THEN** `completed` 是 3、`success` 是 2、`unavailable` 是 1、`failed` 是 0、`fetching` 是 1、`percent` 是 75

#### Scenario: 排队位置
- **WHEN** 任务还在排队
- **THEN** `queue_position` 是它在队列里前面还有的任务数加一；运行中或已结束时为 `null`

### Requirement: 地区明细
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/regions`，每个请求地区一条记录，包含 `country_code`、`status`、`availability_reason`、`evidence_type`、`retryable`、`http_status`、`source_url`、`final_url`、`checked_at`、`cache_hit`、`attempts`、`error_code` 与 `next_retry_at`（若有）。`UNAVAILABLE` 的地区 SHALL 带证据字段且没有价格快照。

#### Scenario: 确认不可用的地区
- **WHEN** 某地区被证据确认为不可用
- **THEN** 该地区的 `status` 是 `UNAVAILABLE`，`evidence_type` 非空，`retryable` 是 `false`

### Requirement: 取消、重试与重新检查
系统 SHALL 提供 `POST /api/v1/tasks/{task_id}/cancel`、`/retry` 与 `/recheck`。取消已结束的任务 SHALL 返回 409；对未结束的任务发起重试或重新检查 SHALL 返回 409；没有可重试或可重新检查的地区时 SHALL 返回 409 并说明原因。重试与重新检查成功时 SHALL 返回 202 与新任务，新任务的 `parent_task_id` 指向原任务。

#### Scenario: 重试失败地区
- **WHEN** 对一个有网络错误地区的任务发起重试
- **THEN** 返回 202，新任务只包含出错的地区，原任务不变

#### Scenario: 重新检查不可用地区
- **WHEN** 对一个有确认不可用地区的任务发起重新检查
- **THEN** 返回 202，新任务只包含不可用的地区并强制刷新

#### Scenario: 没有可重试的地区
- **WHEN** 任务里没有出错的地区
- **THEN** 返回 409 与错误码 `NOTHING_TO_RETRY`

### Requirement: 商品分组
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/products`，返回这次任务的比价版本与标准商品列表。每个商品 SHALL 带商品 ID、名称、归并方法、各地区的成员（地区与当地名称）与可比地区数。

#### Scenario: 查看商品分组
- **WHEN** 任务完成了 3 个地区的比价
- **THEN** 每个标准商品列出它在这些地区的成员，可比地区数与有效价格的地区数一致

### Requirement: 单商品比价
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/comparison`，参数含 `product_id`、`result_version`、`baseline_region`、`sort`、`order`、`page`、`page_size`，以及可选筛选 `regions`、`currencies`、`price_status`、`min_converted`、`max_converted`、`valid_only`。响应 SHALL 包含 `task_id`、`result_version`、`product`、`target_currency`、`scope`、`exchange`、`summary`、`items` 与 `pagination`。全部请求地区 SHALL 各有一条记录，缺失价格由地区记录派生，不制造价格快照；`scope` 的各分类互斥且之和等于请求地区数。没有可比地区时汇总金额为 `null`，接口仍返回 200。

#### Scenario: 默认包含不可比地区
- **WHEN** 不加筛选地读取一个商品的比价
- **THEN** `items` 的 `total` 等于请求地区数，不可用地区的 `price_status` 是 `APP_UNAVAILABLE`、折算价为 `null`

#### Scenario: 基准地区不可用
- **WHEN** 指定的基准地区没有有效价格
- **THEN** `summary.baseline_price` 是 `null`，各条目的 `saving_vs_baseline_percent` 是 `null`

#### Scenario: 按指定版本读取
- **WHEN** 指定 `result_version` 为一次换算产生的版本
- **THEN** 返回该版本的折算结果与它使用的汇率批次

### Requirement: 地区与商品矩阵
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/matrix`，行是请求地区，列是标准商品，每个单元格带 `price_status` 与本地价格、折算价格；可用 `price=local|converted` 选择展示哪种金额。每列 SHALL 独立标出最低价，不对不同商品的价格互相排名。

#### Scenario: 读取矩阵
- **WHEN** 任务有 2 个商品、3 个地区，其中 1 个地区不可用
- **THEN** 矩阵有 3 行 2 列，不可用地区整行的 `price_status` 是 `APP_UNAVAILABLE`

### Requirement: 未匹配商品
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/unmatched`，返回未匹配清单：地区、当地名称、原始价格、金额、货币、采集时间、未匹配原因与候选标准商品。

#### Scenario: 读取未匹配清单
- **WHEN** 某地区有同名不同价的条目
- **THEN** 这些条目出现在未匹配清单里，原因标明冲突

### Requirement: 换算版本
系统 SHALL 提供 `POST /api/v1/tasks/{task_id}/conversions`，请求体含 `target_currency` 与 `refresh_rates`（默认 `false`）。系统 SHALL 基于任务已有的价格建立新的比价版本并返回 `result_version`，不得重新访问 Apple。任务还没有可比的价格时 SHALL 返回 409。

#### Scenario: 切换目标货币
- **WHEN** 对一个已完成的任务以 USD 建立换算版本
- **THEN** 返回新的 `result_version`，Apple 请求数不变，按该版本读取的折算价以 USD 计

### Requirement: 按当前人工分组重新归并
系统 SHALL 提供 `POST /api/v1/tasks/{task_id}/recompare`，用任务已有的价格与当前的人工分组重新归并，生成新的比价版本；原有快照与版本不变，不访问 Apple。任务还没有可比的价格时 SHALL 返回 409。

#### Scenario: 人工分组变化后重新比价
- **WHEN** 调整人工分组后对同一批价格重新归并
- **THEN** 产生新的比价版本，映射版本号是当前值，原有版本不变

### Requirement: 导出
系统 SHALL 提供 `GET /api/v1/tasks/{task_id}/export`，`format` 为 `json` 或 `csv`，可按 `result_version`、`product_id` 与比价接口相同的筛选条件缩小范围。导出 SHALL 默认包含不可用地区，无商品时仍可导出地区执行清单。CSV SHALL 使用 UTF-8，至少包含 App ID、商品名、地区、原始价格、货币、折算价格、汇率、汇率日期、采集时间、匹配状态、地区状态、商品价格状态、不可用原因和来源；缺失金额输出空字段。以 `=`、`+`、`-`、`@` 开头的外部文本 SHALL 做公式注入防护，数值列保持数值语义。

#### Scenario: 导出 CSV
- **WHEN** 以 `format=csv` 导出一个有不可用地区的任务
- **THEN** 返回 `text/csv`，不可用地区各有一行且金额字段为空

#### Scenario: 公式注入防护
- **WHEN** 某条内购的名称以 `=SUM(1,1)` 开头
- **THEN** CSV 里这个名称的单元格以单引号开头，不会被执行为公式

### Requirement: 应用信息
系统 SHALL 提供 `GET /api/v1/apps/{app_id}`，返回 App ID、名称、最近一次查询时间、有价格或页面记录的地区数与标准商品数。应用从未被查询过时 SHALL 返回 404。

#### Scenario: 查询已知应用
- **WHEN** 查询一个已经采集过的应用
- **THEN** 返回它的名称（若有）与已经拿到过页面的地区

### Requirement: 商品映射的读取与更新
系统 SHALL 提供 `GET /api/v1/apps/{app_id}/mappings` 返回当前人工分组与映射版本，`PUT /api/v1/apps/{app_id}/mappings` 整体替换人工分组并返回新的映射版本。每个分组 SHALL 带分组标识、成员（地区与名称）、可选的标签与要并入的目标商品。同一条目重复归属或目标商品不存在时 SHALL 拒绝保存并返回 422。更新不得改动任何历史快照与比价版本。

#### Scenario: 更新映射
- **WHEN** 提交一组把日文的“広告削除”并入 `name:remove ads` 的分组
- **THEN** 返回映射版本加一，读回的分组与提交的一致

#### Scenario: 同一条目重复归属
- **WHEN** 提交的分组里同一条目出现在两个分组中
- **THEN** 返回 422，映射保持不变

### Requirement: 汇率查询
系统 SHALL 提供 `GET /api/v1/exchange-rates`，按 `base` 与 `currencies` 返回每种货币的汇率、汇率日期、是否过期、数据来源与获取时间；没有可用汇率的货币 SHALL 带出缺失原因。

#### Scenario: 查询汇率
- **WHEN** 以 `base=CNY`、`currencies=USD,JPY` 查询
- **THEN** 返回 USD 与 JPY 相对 CNY 的汇率与汇率日期，方向是 1 CNY 等于多少该货币
