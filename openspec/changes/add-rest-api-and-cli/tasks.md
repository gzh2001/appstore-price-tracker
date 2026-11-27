# Tasks

本变更的实现与测试全部离线：接口测试在进程内直接调用 ASGI 应用，Apple 与汇率提供方都是模拟的，时钟可注入，不触网。CLI 测试把命令行接到同一个进程内的应用上。

## 1. 运行时与读取装配

- [x] 1.1 配置新增 `api` 一段（监听地址与端口）；汇率提供方增加列出货币的方法，汇率服务带缓存地提供目标货币清单；验证：`uv run pytest tests/test_config.py tests/test_exchange.py` 通过。
- [x] 1.2 新增 `api/runtime.py`：启动顺序（迁移 → 同步地区清单 → 恢复未完成任务 → 后台循环 → 就绪）与关闭；验证：`uv run pytest tests/test_runtime.py` 通过。
- [x] 1.3 新增 `service/results.py`：从固定的比价条目与地区记录重建归并结果，交给纯计算做筛选、排序、分页与汇总，并装配矩阵与未匹配清单；验证：`uv run pytest tests/test_results.py` 通过。
- [x] 1.4 新增 `service/versions.py`：把执行器收尾时的落库抽出来，供换算与重新归并复用；验证：`uv run pytest tests/test_versions.py tests/test_executor.py` 通过。

## 2. REST API

- [x] 2.1 应用骨架：错误信封、请求标识、参数校验的统一出口、存活与就绪、运行指标；验证：`uv run pytest tests/test_api.py -k "errors or health or metrics"` 通过。
- [x] 2.2 任务：创建（地区模式、幂等、容量错误）、列表、详情与进度、地区明细、取消、重试、重新检查；验证：`uv run pytest tests/test_api.py -k "create or idempotency or list or detail or progress or regions or cancel or retry or recheck"` 通过。
- [x] 2.3 结果：商品分组、单商品比价、矩阵、未匹配、换算、重新归并、导出（含公式注入防护）；验证：`uv run pytest tests/test_api.py -k "products or comparison or matrix or unmatched or conversion or recompare or export"` 通过。
- [x] 2.4 应用信息、人工分组的读取与更新、汇率查询；验证：`uv run pytest tests/test_api.py -k "apps or mappings or exchange"` 通过。
- [x] 2.5 响应时间（NFR-02）；验证：`uv run pytest tests/test_api.py -k "perf"` 通过。

## 3. 命令行

- [x] 3.1 注册 `appstore-price` 命令，实现 `scan`（提交、轮询、筛选、排序、JSON 与 CSV 输出、退出码）与 `serve`；验证：`uv run pytest tests/test_cli.py` 通过。

## 4. 收尾

- [x] 4.1 验收对应 AC-02、03、15、18、19、23、26、35 的接口与 CSV 部分以及 AC-24 的人工分组部分；验证：`uv run pytest tests/test_acceptance_api.py` 通过。
- [x] 4.2 更新根目录 `AGENTS.md` 的目录结构、常用命令与架构约定；验证：文档列出的模块与实际文件一一对应，命令都能执行。

## Workflow follow-up

- 审查通过后用 `openspec-archive-change` 归档本变更。
