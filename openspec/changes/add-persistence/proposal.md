## Why

FR-11 和需求文档 §8.3 要求原始价格、汇率和采集记录可追溯且不可覆盖，缓存复用不能制造新的历史价格点。存储约束如果和调度逻辑混在一起实现，很难单独验证这些规则，所以先把表结构、迁移和仓储层独立建好。

## What Changes

- 数据表与迁移（需求文档 §8）：`apps`、`storefronts`、`crawl_tasks`、`crawl_results`、`iap_products`、`product_aliases`、`price_snapshots`、`fx_batches`、`exchange_rates`、`comparison_versions`、`comparison_items` 共 11 张表，使用 Alembic 迁移，启动时执行迁移。
- 完整性约束（§8.3）：`crawl_results` 对 `(task_id, country_code)` 唯一；`exchange_rates` 对 `(batch_id, quote_currency)` 唯一；`iap_products` 在有稳定商品 ID 时对 `(app_id, apple_product_id)` 条件唯一；按查询需要建立索引。
- 不可变与引用语义（§8.3）：原始名称、金额、来源和采集时间写入后不覆盖；缓存命中通过 `cache_source_id` 引用旧采集记录和快照；新映射、新汇率或重新解析产生新版本。
- 金额存储（FR-04）：金额与汇率以规范化十进制文本存储，读写往返无损；排序与计算不依赖文本字典序。
- SQLite 运行参数（§8.3）：启用外键约束、WAL 和合理的忙等待超时，限制长写事务。
- 仓储层：为各表提供数据访问接口，供 [add-crawl-task-executor](../add-crawl-task-executor/proposal.md) 和 [add-rest-api-and-cli](../add-rest-api-and-cli/proposal.md) 使用。

不包含：任务执行、缓存命中判定、比价结果的查询装配，这些在后续变更中实现。

## Capabilities

### New Capabilities

- `persistence`: 价格、汇率、采集记录与比价版本的持久化及完整性约束。

### Modified Capabilities

无。

## Impact

- 负责 `backend/src/appstore_tracker/models.py`、`storage/`、`backend/migrations/` 和 `backend/alembic.ini`；新增依赖 SQLAlchemy 2、Alembic。
- 前置变更为 [add-comparison-core](../add-comparison-core/proposal.md)，须先归档；本变更使用其定义的状态与数据类型。
- 验收：迁移可从空库建起并可在已有数据上升级；§8.3 每条约束各有测试；十进制金额往返无损。
- 待定：
  - 人工分组以 `product_aliases` 表为唯一事实来源（用户决定手动分组属于 P0），不另设 YAML 文件。
  - `storefronts` 以 `config/storefronts.yaml` 为事实来源，表中只保存启动时同步的快照，供外键与历史名称使用。
  - 幂等键（需求文档 §7.1）在 §8.2 中没有落库字段，需补充。
