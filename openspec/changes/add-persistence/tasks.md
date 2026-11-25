# Tasks

本变更只建表结构、迁移和仓储层，不含任务执行与缓存命中判定。测试一律用临时目录里的 SQLite 文件，不触网。

## 1. 依赖与骨架

- [x] 1.1 通过 uv 添加 `sqlalchemy`、`aiosqlite`、`alembic`，用 Alembic 初始化 `backend/migrations/` 与 `backend/alembic.ini`；验证：`uv sync --locked` 成功，`uv run alembic heads` 能列出版本。

## 2. 表结构与迁移

- [x] 2.1 新增 `models.py`，按需求文档 §8.2 定义 11 张表，并补上幂等键、语言策略、解析器版本、商品标识等落库字段；验证：`uv run pytest tests/test_models.py` 通过，覆盖表的数量、唯一约束与外键。
- [x] 2.2 编写迁移并在启动时自动升级；验证：`uv run pytest tests/test_migrations.py` 通过，覆盖从空库建起、在已有数据上升级、重复启动。

## 3. 运行参数与金额

- [x] 3.1 实现数据库连接：外键约束、WAL、忙等待超时、写事务开始即取写锁；验证：`uv run pytest tests/test_storage.py -k pragma` 通过。
- [x] 3.2 实现金额类型：规范化十进制文本，读写往返无损；验证：`uv run pytest tests/test_storage.py -k amount` 通过。

## 4. 不可变与引用

- [x] 4.1 用数据库触发器保证价格快照、汇率、比价版本与终态采集事实不可改；验证：`uv run pytest tests/test_storage.py -k immutable` 通过。
- [x] 4.2 实现缓存命中时通过 `cache_source_id` 引用旧采集记录；验证：`uv run pytest tests/test_storage.py -k cache` 通过，价格快照条数不变。

## 5. 仓储层

- [x] 5.1 实现应用、地区快照与任务的仓储，含幂等键；验证：`uv run pytest tests/test_repositories.py -k "app or storefront or task"` 通过。
- [x] 5.2 实现采集记录与价格快照的仓储，含可复用采集与不可用负缓存的查询；验证：`uv run pytest tests/test_repositories.py -k "result or snapshot"` 通过。
- [x] 5.3 实现商品与人工分组的仓储，`product_aliases` 是唯一事实来源；验证：`uv run pytest tests/test_repositories.py -k "product or group"` 通过。
- [x] 5.4 实现汇率批次与比价版本的仓储；验证：`uv run pytest tests/test_repositories.py -k "fx or comparison"` 通过。

## 6. 收尾

- [x] 6.1 更新根目录 `AGENTS.md` 的目录结构、常用命令与技术栈；验证：文档列出的模块与实际文件一一对应，命令都能执行。

## Workflow follow-up

- 审查通过后用 `openspec-archive-change` 归档本变更。
