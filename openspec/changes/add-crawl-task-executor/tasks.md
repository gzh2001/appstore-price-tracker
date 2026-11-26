# Tasks

本变更的实现与测试全部离线：Apple 传输层用 `httpx.MockTransport` 模拟，时钟与休眠可注入，不触网。遵守 AGENTS.md“抓取约束”一节。

## 1. 闸门与抓取

- [x] 1.1 新增 `crawler/limiter.py`：可注入的时间源；闸门管全局与任务级在途上限、请求启动速率（不允许突发）与全局冷却；验证：`uv run pytest tests/test_limiter.py` 通过，覆盖 crawl-scheduling 规格里在途上限、启动间隔、退避不占许可、429 与 `Retry-After` 的全部场景。
- [x] 1.2 新增 `crawler/fetch.py`：服务端构造请求地址、手工跟随跳转并逐跳校验、限制跳转次数与响应体大小、超时与错误码、iTunes Lookup；验证：`uv run pytest tests/test_fetch.py` 通过，覆盖 iap-crawling 规格的全部场景。

## 2. 可用性判定

- [x] 2.1 新增 `crawler/availability.py`：把一次抓取的结果判成地区状态，404/410 的佐证规则，证据字段；验证：`uv run pytest tests/test_availability.py` 通过，覆盖 region-availability 规格里“按页面内容判定”“404 需要佐证”“错误不是不可用的证据”的全部场景。

## 3. 存储补充

- [x] 3.1 新增迁移 `0003`：价格快照允许且只允许回填一次首次匹配结论，并补上对应的仓储方法；验证：`uv run pytest tests/test_migrations.py tests/test_storage.py -k "migrations or first_match"` 通过，模型与迁移仍然一致。

## 4. 任务执行器

- [x] 4.1 新增 `service/executor.py` 的提交与调度：固化地区集合、原子校验容量、先进先出队列、同时运行上限、按任务轮流发出请求；验证：`uv run pytest tests/test_executor.py -k "submit or queue or fairness"` 通过。
- [x] 4.2 实现地区处理：正缓存与负缓存、合并相同的在途请求、有限重试与全局冷却、404 的佐证；验证：`uv run pytest tests/test_executor.py -k "cache or flight or retry or unavailable or corroborate"` 通过。
- [x] 4.3 实现任务生命周期：进度与阶段、结果判定、协作式取消、任务超时、重试与重新检查、重启恢复；验证：`uv run pytest tests/test_executor.py -k "progress or verdict or cancel or deadline or retry or recover"` 通过。
- [x] 4.4 实现结果落库与运行指标；验证：`uv run pytest tests/test_executor.py -k "persist or metrics"` 通过。

## 5. 端到端与收尾

- [x] 5.1 用模拟的 Apple 传输层跑通验收场景 AC-03、11、12、13、16、17、21、25、27～34、36、37；验证：`uv run pytest tests/test_acceptance.py` 通过。
- [x] 5.2 更新根目录 `AGENTS.md` 的目录结构、常用命令与架构约定；验证：文档列出的模块与实际文件一一对应，命令都能执行。

## Workflow follow-up

- 审查通过后用 `openspec-archive-change` 归档本变更。
