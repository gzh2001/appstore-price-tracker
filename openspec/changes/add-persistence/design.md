# Design

## Context

动机与范围见 proposal.md，表结构与约束以需求文档 §8 为准。前置变更 add-comparison-core 已定义状态枚举、`Decimal` 金额、汇率批次（`RateBatch`）与不可变的人工分组（`GroupSet`），本变更负责把它们落到 SQLite。

需求文档 §7.1 要求任务提交幂等，但 §8.2 的 `crawl_tasks` 没有对应字段；§5.8 说价格缓存键包含 App ID、地区、语言策略及解析器版本，`crawl_results` 也没有语言与解析器版本。这些字段在表设计里补上。

## Goals / Non-Goals

**Goals:**

- 表结构、迁移与仓储层可以脱离调度逻辑单独测试。
- 原始事实写入后不可覆盖，这条规则由数据库自己保证，不靠调用方自觉。
- 金额不经过二进制浮点，也不靠文本字典序排序。

**Non-Goals:**

- 不实现任务执行、缓存命中判定与比价结果的查询装配。
- 不长期保存原始 HTML。

## Decisions

### D1 用 SQLAlchemy 2 的异步会话配 aiosqlite，迁移走同步驱动

应用运行时用 `sqlite+aiosqlite` 异步引擎，因为任务执行器与接口都是异步的。Alembic 迁移用 Python 自带的同步 `sqlite` 驱动执行，迁移是启动时的一次性动作，没有必要引入异步事件循环；把配置里的地址从 `sqlite+aiosqlite://` 换成 `sqlite://` 即可。

备选是异步 Alembic 模板。不采用的原因：它要求调用方提供事件循环，而“启动时升级”在同步的启动钩子里更简单，命令行下也照常可用。

实现时发现 Alembic 按系统区域编码读取 `alembic.ini`（中文 Windows 上是 GBK，C 区域的容器里是 ASCII），所以这个文件必须保持纯 ASCII，中文说明放在 `migrations/README`。

### D2 表结构：以 §8.2 为准，补齐缺的字段

| 表 | 在 §8.2 之外补上的字段 | 原因 |
| --- | --- | --- |
| `crawl_tasks` | `idempotency_key`、`force_refresh` | §7.1 的幂等控制；强制刷新决定能否复用缓存 |
| `crawl_results` | `language`、`parser_version`、`cache_expires_at` | §5.8 的价格缓存键；§8.3 的负缓存过期时间 |
| `iap_products` | `product_key` | 前置变更的确定性商品标识，`(app_id, product_key)` 唯一 |
| `product_aliases` | `app_id`、`group_key` | 一个条目在一个应用内只能属于一个分组，由 `(app_id, country_code, alias)` 唯一来保证 |
| `price_snapshots` | `position`、`repeat_count`、`unmatched_reason` | 保持页面顺序；完全相同的重复条目合并后的次数；采集当时的匹配结论 |
| `fx_batches` | `error`、`missing` | 整次请求失败的原因与各货币缺汇率的原因 |
| `exchange_rates` | `stale` | 过期标记是每种货币各自的 |
| `comparison_items` | `price_status`、`notes` | 比价结果的地区状态与提示 |

所有主键都是应用生成的文本，不用自增整数：任务号、版本号要在创建时就知道并返回给调用方。

查询索引：任务按 `(status, created_at)` 与 `(app_id, created_at)`，采集记录按 `(country_code, status, fetched_at)` 与 `(country_code, cache_expires_at)`，价格快照按 `(crawl_result_id)`、`(product_id, collected_at)`、`(currency, collected_at)`，别名按 `(app_id, country_code, alias)`。

### D3 金额用类型装饰器存成规范化十进制文本

`Amount` 把 `Decimal` 写成不带指数的十进制文本，读回时还原成 `Decimal`。往返无损：`19.90` 读回仍是 `19.90`，位数不变。需要按金额排序时把值读到内存里用 `Decimal` 比较，不写 `ORDER BY amount`。

### D4 不可变靠触发器，不靠约定

| 表 | 规则 |
| --- | --- |
| `price_snapshots`、`exchange_rates`、`fx_batches`、`comparison_versions`、`comparison_items` | 禁止 `UPDATE` |
| `crawl_results` | 终态之后，事实字段（状态、来源、采集时间、错误码、可用性证据、缓存来源）不可改；`next_retry_at`、`cache_expires_at` 仍可维护 |

终态集合取 `domain.py` 的 `REGION_TERMINAL_STATUSES`，在迁移里写成固定的值列表，测试会核对两边一致。

备选是只在仓储层不提供更新方法。不采用的原因：需求文档 §8.3 把“不可覆盖”列为持久化策略，应当由数据库强制，后续任何新代码都绕不过去。

### D5 人工分组与 `product_aliases` 的对应

`GroupSet` 里的每个 `ManualGroup` 对应一个标准商品：新建的分组对应 `product_key = group_id` 的商品，并入已有商品的分组对应目标商品。每个成员是一行别名：`country_code` 与 `alias`（标准化名称）是成员，`group_key` 是它所在的分组，`mapping_version` 是当时 `GroupSet` 的版本号。

读回时按 `group_key` 归组：`product_key` 等于 `group_key` 的分组是新建的，标签取商品的 `canonical_name`；否则是并入，`target` 取 `product_key`。版本号取各行 `mapping_version` 的最大值。新建的分组没给标签时，商品的展示名取第一个成员的名称，读回时标签为空。

整组保存在一个事务里：替换该应用原有的别名并写入新的。已有的标准商品不删除，历史快照还引用它们。条目重复归属由唯一约束拦下，保存被拒绝，原有分组保持不变。`GroupSet` 里的分组按标识升序排列，所以读回的集合与保存前相等。

### D6 仓储层的事务边界

每个仓储方法自带一个短事务，不在方法之间共享会话。“任务创建 + 幂等键”依赖唯一索引：键已存在时返回已有任务。缓存命中时，新任务的地区记录只写 `crawl_results` 一行并把 `cache_source_id` 指向旧记录，不复制价格快照；读比价结果时沿 `cache_source_id` 找到旧记录的快照。

## Risks / Trade-offs

- [触发器让后续改表变麻烦] → 改表必须走迁移，迁移里同步修改触发器；这正是需求要的约束。
- [同步驱动做迁移与异步引擎并存] → 两者指向同一个文件，迁移在引擎启动之前完成，不并存运行。
- [文本存金额不能直接用 SQL 排序] → 排序在内存里做，数据量是单个应用的几十个商品乘几十个地区，可以接受。

## Migration Plan

全新建库，没有历史数据要迁移。首次部署时启动即建表。

## Open Questions

无。
