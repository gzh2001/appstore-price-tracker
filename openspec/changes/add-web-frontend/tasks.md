# Tasks

本变更的前端测试都不触网：组件测试用固定的接口响应，端到端测试让页面经开发代理访问一个只听本机的假接口，由它按固定响应作答。命令若未特别说明，都在 `frontend/` 下执行。

## 1. 工程骨架与基础设施

- [x] 1.1 新建 `frontend/`：Nuxt 3 单页应用（`ssr: false`）、TypeScript、Element Plus、Pinia、ECharts，pnpm 锁文件，并在 `pnpm-workspace.yaml` 里放行 esbuild 的构建脚本；验证：`pnpm install --frozen-lockfile` 与 `pnpm generate` 成功，产物在 `.output/public`。
- [x] 1.2 类型与接口调用：`types/api.ts` 对照后端的响应模型；`useApi` 把错误信封、HTTP 状态与 `Retry-After` 整理成一种错误对象；验证：`pnpm test tests/unit/api.test.ts` 通过。
- [x] 1.3 纯函数：状态文字与色调、十进制字符串的比较与排序、金额与时间的展示；验证：`pnpm test tests/unit` 通过。
- [x] 1.4 状态与轮询：偏好与最近查询两个 store，`useTaskPolling`（2 秒、不可见时 10 秒、出错退避、终态停止）；验证：`pnpm test tests/unit tests/composables tests/stores` 通过。
- [x] 1.5 全局布局与设计规范：顶部导航（手机端折叠）、配色与间距变量、状态标签组件；验证：`pnpm test tests/components/StatusTag` 与 `pnpm typecheck` 通过。

## 2. 查询与任务

- [x] 2.1 查询表单：应用输入、地区范围与地区选择器（搜索、分组、全选、清空、已选数量）、目标货币、强制刷新、提交校验与防重复提交；验证：`pnpm test tests/components/AppSearchForm` 通过。
- [x] 2.2 队列已满时保留输入并按 `Retry-After` 倒计时；最近查询；验证：`pnpm test tests/components/AppSearchForm tests/components/RecentTasks` 通过。
- [x] 2.3 任务列表页与任务进度页：分页列表、轮询、进度条与互斥分类、地区状态表、取消、重试、重新检查、查看已有结果（未结束时标记临时视图）；验证：`pnpm test tests/components tests/pages` 通过。

## 3. 比价结果

- [x] 3.1 结果页骨架：应用头部与采集信息、商品与目标货币与基准地区的选择、视图切换、刷新价格；验证：`pnpm test tests/pages` 通过。
- [x] 3.2 价格概览与图表：并列最低价、基准地区不可用的说明、不可比较、横向柱状图（最低的前 15 个、可切换全部、缺失不画成 0）；验证：`pnpm test tests/components/PriceSummary tests/components/PriceBarChart` 通过。
- [x] 3.3 价格明细表：各列、按十进制比较排序、搜索、筛选、分页、复制金额、固定地区列、不可比的排在末尾；验证：`pnpm test tests/components/PriceComparisonTable` 通过。
- [x] 3.4 缺失结果与汇率信息：缺汇率时显示本地价格、全部不可用时的空状态、汇率来源与过期提示；验证：`pnpm test tests/components/ExchangeRateInfo tests/pages` 通过。
- [x] 3.5 地区矩阵：折算价与本地价切换、每列独立标出最低价、固定首列与表头、地区筛选、单元格状态；验证：`pnpm test tests/components/PriceMatrix` 通过。
- [x] 3.6 未匹配与异常地区视图：未匹配清单（原因、候选）、异常地区列表与重试、重新检查的入口；验证：`pnpm test tests/components/UnmatchedProducts` 通过。
- [x] 3.7 手动分组：选择条目、归为新商品或并入已有商品、带上已有分组保存、重新归并后更新结果、被拒绝时保留选择；验证：`pnpm test tests/components/ManualGroupDialog` 通过。
- [x] 3.8 导出：JSON 与 CSV，带当前的版本与筛选条件，导出前说明范围；验证：`pnpm test tests/pages` 通过。

## 4. 响应式、可访问性与端到端

- [x] 4.1 响应式：手机、平板、桌面三个断点，表格与矩阵在各自区域里横向滚动，手机端导航折叠、明细表不渲染次要列；验证：`pnpm test:e2e --project=mobile` 通过。
- [x] 4.2 键盘操作：只用键盘走完查询流程，焦点可见、标签完整；验证：`pnpm test:e2e -g 键盘` 通过。
- [x] 4.3 端到端用的固定响应：用后端的测试脚手架导出各接口的真实响应；验证：在仓库根目录执行 `uv run --project backend python backend/scripts/export_frontend_fixtures.py frontend/tests/e2e/fixtures` 后，`pnpm test tests/e2e/fixtures.test.ts` 通过。
- [x] 4.4 端到端用例：AC-22 三种视口下“输入应用 → 进度 → 比价 → 导出”，AC-17 刷新后恢复，AC-32 全部不可用，AC-35 不可用基准与状态一致，AC-24 手动分组，NFR-09 没有整页横向溢出，队列已满时的倒计时；验证：`pnpm test:e2e` 全部通过。

## 5. 收尾

- [x] 5.1 后端的地区清单接口返回分组字段，补接口测试并更新 rest-api 规格的场景；验证：在 `backend/` 下 `uv run pytest tests/test_api.py -k storefronts` 通过。
- [x] 5.2 更新根目录 `AGENTS.md`（目录结构、常用命令、约定）；验证：文档列出的文件与实际一一对应，命令都能执行。

## Workflow follow-up

- 审查通过后用 `openspec-archive-change` 归档本变更。
