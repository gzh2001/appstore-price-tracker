## Why

FR-17 和 FR-18 是本项目风险最高的部分：所有任务共享 5 个在途请求和每秒 2 次的启动速率，退避和排队不能占许可，取消与超时必须完整释放资源；同时要把“应用在该地区不可用”与“抓取失败”区分开，避免把一次 404 误判成下架。这些行为横跨抓取、判定、缓存和任务生命周期，需要独立成一个变更把设计钉死并单独评审。

## What Changes

- 安全抓取（FR-03 的抓取部分）：请求地址由服务端按地区与 App ID 重新构造，不带 slug（用户决定）；不跟随未经校验的跳转，每次重定向重新检查目标域名、地区和 App ID，允许查询串被改写或丢弃；限制响应体大小、重定向次数和超时；不请求 robots.txt 禁止的路径。
- 语言策略：请求默认带 `?l=en` 统一商品名语言，并记录页面实际语言；语言未生效不视为错误（验证结论见 docs/poc/m0-report.md 的 POC-04）。
- 地区不可用的判定采用验证报告 POC-07 的规则：404 空壳页加佐证（同一应用在其他地区可用，或 iTunes Lookup 佐证）才判 `UNAVAILABLE`，否则为 `AVAILABILITY_UNKNOWN`。
- 并发与调度（FR-17）：全局在途 5、单任务在途 3、请求启动间隔至少 500 毫秒且不允许初始突发、同时运行任务 3、等待任务 30、单任务地区 200、全局待处理地区 1000，均为可配置默认值而非 Apple 官方配额；按任务轮询公平调度；重试与重定向计入限速；退避等待不占在途许可；遇到 429 尊重 `Retry-After` 并对上游设置全局冷却；并发请求合并（single-flight），键为 `(app_id, country_code, language_policy, parser_version)`。
- 地区可用性判定（FR-18）：按证据把地区结果判为 `SUCCESS`、`PARTIAL_PARSE`、`NO_IAP`、`NOT_LISTED`、`UNAVAILABLE`、`AVAILABILITY_UNKNOWN`、`REGION_MISMATCH`、`RATE_LIMITED`、`ACCESS_DENIED`、`PARSE_ERROR`、`NETWORK_ERROR` 等；404/410 没有明确证据时只判不确定；不可用地区保存证据，不创建商品或价格快照。
- 负缓存（FR-18）：确认不可用的结果使用独立负缓存，默认 6 小时，到期或强制刷新后允许重新验证；错误与不确定状态不写入负缓存。
- 任务生命周期（FR-08）：`QUEUED`、`RUNNING`、`SUCCEEDED`、`PARTIAL_SUCCESS`、`FAILED`、`CANCELLED`、`INTERRUPTED` 七种任务状态和抓取阶段记录；进度按互斥分类计数并与总数对账；协作式取消；任务超时停止调度并标记未完成地区；重试创建关联原任务的新任务；提交时固化地区集合并原子校验容量。
- 缓存与复用（FR-08）：价格缓存键含 App ID、地区、语言策略和解析器版本；命中缓存时展示原采集时间；强制刷新仍受限速约束。
- 重启恢复：服务重启后把未完成任务标记为 `INTERRUPTED`（需求文档允许“标记中断”或“按明确策略恢复”，取前者）；MVP 固定单个任务执行进程。
- 运行指标（FR-17）：在服务层提供运行任务数、排队任务数、Apple 在途数、请求启动速率、重试次数、冷却剩余时间和缓存命中率。

## Capabilities

### New Capabilities

- `iap-crawling`: 单个地区页面的安全抓取与请求构造。
- `crawl-scheduling`: 全局与任务级的并发、速率、队列、重试与退避。
- `region-availability`: 地区可用性判定、证据留存与负缓存。
- `task-management`: 查询任务的状态机、进度、取消、重试与恢复。

### Modified Capabilities

无。

## Impact

- 负责 `backend/src/appstore_tracker/crawler/` 和 `service/` 中的任务执行服务，不含 HTTP 层；不新增依赖，限速、退避与重试用标准库 asyncio 实现（需求文档 §4.1 列出的 Tenacity、aiolimiter 不采用，理由见设计 D2）；服务启动流程接入执行器与重启恢复。
- 前置变更为 [add-persistence](../add-persistence/proposal.md)，须先归档。合规说明：Apple 媒体服务条款禁止自动化抓取，用户在知悉后决定继续低频抓取（见 docs/poc/m0-report.md 的 POC-06）；实现时遵守该节列出的约束。不可用判定规则见同一报告的 POC-07。
- 验收对应 AC-03、11～13、16、17、21、25、27～34、36、37。Apple 传输层全程用模拟，时钟与休眠可注入，测试不触网。
- 待定：`PRODUCT_UNAVAILABLE` 的证据来源取决于验证结论；公开页面给不出“某商品在该地区不可购买”的证据，P0 中没有任何路径会产生这个状态，仅保留枚举值。`NO_IAP` 只在页面明确写出没有内购时产生（例如验证样例里的维基百科）。
