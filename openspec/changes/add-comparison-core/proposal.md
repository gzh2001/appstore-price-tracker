## Why

需求文档 §3 的六条核心规则——价格缺失不是零元、解析失败不是没有内购、商品未匹配不是商品下架、汇率缺失不能按 1 换算等——是全项目数据正确性的地基，它们全部落在“页面 → 解析 → 标准化 → 匹配 → 换算 → 比价”这条纯计算链路上。把这条链路做成一个不联网、不落库的变更，可以用固定样例把每条规则测透，后续的抓取、存储和接口都建立在它之上。

## What Changes

- 应用识别（FR-01）：解析完整 URL、省略 slug 的 URL 和纯数字 App ID，提取 App ID、原地区与 slug；只接受 `https://apps.apple.com/` 域名和合法数字 ID，其余输入拒绝。
- 页面解析（FR-03 的解析器部分）：解析器采用统一契约，页面 HTML 进，带 `apple_product_id`、`raw_price`、`amount`、`currency`、`parse_status`、`parser_version` 的采集结果出；按 POC 结论实现内嵌结构化数据解析，DOM 解析作为回退；数据范围标记为 `public_page`，不把公开列表数量描述为应用全部内购。
- 价格标准化（FR-04）：金额使用 `Decimal`；支持千位分隔符、小数逗号、Unicode 空格和前后置货币符号；符号歧义无法消解时保留原始文本并标记待解析，不进入排名。
- 汇率（FR-05，以及 FR-17 中汇率服务的条目）：提供方抽象与 Frankfurter V2 实现；按本地货币集合批量获取；同一次比价绑定一个汇率批次并保留各币种实际日期；缓存默认 6 小时；汇率服务在途请求上限 2 并合并相同批次；汇率缺失、过期或日期不一致时的状态表达。
- 商品匹配（FR-06）：按“已验证商品 ID → 人工分组 → 无冲突的标准化名称”的顺序归并；模糊相似只作候选；未匹配商品独立成组。
- 人工分组（FR-12 的核心部分提前到 P0，用户决定）：用户可把无法自动匹配的内购手动归为一个标准商品，或并入已有商品；匹配引擎归并时使用这些分组并保留分组版本。分组的存储、接口和操作界面分别在 add-persistence、add-rest-api-and-cli、add-web-frontend 中实现。
- 比价计算（FR-07）：按标准商品比较地区价格，计算最低价（含并列）、最高价、差额、较最低价涨幅和较基准地区差异；按地区、货币、状态、匹配状态和价格范围筛选；返回互斥的地区分类计数；按地区状态与匹配结果派生每个地区的商品价格状态。
- 切换目标货币（FR-05）：换算只产生新的换算结果，不触碰原始价格。
- 离线集成：固定样例页面加给定汇率输入，输出完整比价结果，作为本变更的端到端验证。

不包含：向 Apple 发起真实请求、结果与缓存的落库、任务与并发调度，它们分别在 [add-persistence](../add-persistence/proposal.md) 和 [add-crawl-task-executor](../add-crawl-task-executor/proposal.md) 中实现。

## Capabilities

### New Capabilities

- `app-identification`: 从 App Store URL 或数字 ID 识别应用。
- `iap-parsing`: 从页面内容提取内购条目并标注解析状态。
- `price-normalization`: 价格文本与货币的标准化。
- `product-matching`: 跨地区商品归并与未匹配标识。
- `exchange-rates`: 汇率获取、批次、缓存口径与货币换算。
- `price-comparison`: 单商品比价的计算口径、筛选与状态派生。

### Modified Capabilities

无。

## Impact

- 负责 `backend/src/appstore_tracker/` 下的 `parser/`、`exchange/`、`service/` 等核心模块和 `backend/tests/`；新增依赖 HTTPX、BeautifulSoup4、lxml、Babel（需求文档 §4.1）。
- 前置变更为 [setup-backend-baseline](../setup-backend-baseline/proposal.md)，须先归档；其验证结论（数据来源、商品 ID、`?l=` 效果、地区货币与汇率覆盖）回填到本变更的 design.md。
- 验收对应 AC-01、04～10、13、14，以及 AC-23 的判定部分。外部 HTTP 一律用模拟传输层，测试不触网。
- 验证结论对匹配的影响见 docs/poc/m0-report.md：页面没有商品 ID，名称会被本地化，同一地区存在同名不同价和完全相同的条目，所以名称匹配必须保守，人工分组是必需功能。
- 待定：标准商品跨任务的身份如何保持（FR-13 历史功能的前提）；匹配状态与匹配方法的枚举命名在需求文档中不一致（`NAME_MATCH` 与 `NORMALIZED_NAME`），需在 design.md 统一。
