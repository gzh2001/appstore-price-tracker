# AGENTS.md

## 项目概述

appstore-price-tracker（App Store 内购价格查询与比价平台）。需求基线是
`reference/appstore-price-tracker-requirements-v1.1.md`，FR、NFR、AC、POC 的编号均指该文档。P0 拆成 7 个
OpenSpec 变更，范围与依赖顺序见各变更的 `proposal.md`。

M0 技术验证已完成，结论见 `docs/poc/m0-report.md`；写规格和设计前先读它的“对后续设计的影响”一节。
其中最重要的几条：

- 页面没有商品 ID，名称会被本地化，还有同名不同价。跨地区匹配以名称为主，用户手动分组是必需功能（P0）。
- 页面没有货币代码。货币靠价格文本的符号加地区清单里已验证的默认货币确定；`$` 不等于美元。
- `?l=en` 能把商品名统一为英文，但只在语言可用时生效，要读 `<html lang>` 确认。
- 地区不可用与“应用不存在”返回同一个 404 空壳页，需要其他地区可用或 iTunes Lookup 作佐证才能判定。

## 抓取约束

Apple 媒体服务条款禁止自动化抓取。用户在知悉后决定继续低频抓取，风险由用户承担；需求文档 §1.2 仍写着
相反的约定，尚未更新。实现抓取时必须遵守：

- 低频；使用可识别的 User-Agent，不伪装浏览器。
- 遇到 403、429 时停止并退避，不轮换身份或代理绕过限制。
- 不请求 robots.txt 禁止的路径；数据只取自应用页面 HTML。
- 请求地址和来源地址不带 slug，即 `/{地区}/app/id{AppID}`。
- 这些约束落在代码里：所有对 Apple 的请求都经过 `crawler/limiter.py` 的闸门，请求地址只由
  `app_identity.build_storefront_url` 构造。在途上限、启动速率、重试次数等默认值是系统初始值，不是
  Apple 官方配额。

## 技术栈

- Python >= 3.13，解释器由 `backend/.python-version` 钉为 3.13
- HTTP 服务用 FastAPI（由 uvicorn 启动），命令行用 Typer；数据模型用 Pydantic，HTTP 客户端用 HTTPX，
  配置用 PyYAML；页面解析用 BeautifulSoup4 + lxml
- 数据库是 SQLite：SQLAlchemy 2（异步，aiosqlite）做数据访问，Alembic 管迁移
- 限速、退避、重试与合并请求用标准库 asyncio 实现，不引入 Tenacity、aiolimiter
- 包管理使用 **uv**（锁文件在 `backend/uv.lock`），不要用 pip 安装依赖
- 测试用 pytest，静态检查用 ruff
- 前端是 Nuxt 3 的单页应用（`ssr: false`，产物是静态文件）：TypeScript、Vue 3、Element Plus、Pinia、ECharts
  （`echarts/core` 按需引入，SVG 渲染器）。包管理使用 **pnpm**（锁文件在 `frontend/pnpm-lock.yaml`），不要用
  npm 或 yarn
- 前端测试用 Vitest（`@nuxt/test-utils` 的 Nuxt 环境）与 Playwright（Chromium）

## 常用命令

在 `backend/` 下执行：

```bash
uv sync --locked                      # 安装/同步锁定依赖
uv add <package>                      # 添加依赖（勿用 pip）
uv run pytest                         # 全部测试
uv run pytest tests/test_config.py    # 运行单个测试文件
uv run pytest tests/test_acceptance.py        # 需求文档 §12.2 的验收用例（约 30 秒）
uv run pytest tests/test_acceptance_api.py    # 验收用例里走 HTTP 接口与导出的部分（约 30 秒）
uv run pytest tests/test_api.py               # 接口测试（约 2 分钟）
uv run ruff check .                   # 静态检查
uv run alembic heads                  # 列出迁移版本
uv run alembic -x database=sqlite:///data/appstore.db upgrade head   # 手工迁移某个库
```

在 `frontend/` 下执行：

```bash
pnpm install --frozen-lockfile          # 安装锁定依赖（会顺带执行 nuxt prepare，生成 .nuxt/）
pnpm dev                                # 开发服务器，/api 代理到本机 8000 端口的后端
pnpm generate                           # 构建静态站点到 .output/public
pnpm typecheck                          # 类型检查
pnpm test                               # 全部单元、组件与页面测试（约 1 分钟）
pnpm test tests/components/PriceComparisonTable    # 只跑一部分；筛选参数直接跟在后面，不要加 --
pnpm test:e2e                           # 端到端测试：自动起假接口与开发服务器，三种视口共 39 个用例（约 3 分钟）
pnpm test:e2e --project=mobile          # 只跑手机宽度
```

在仓库根目录执行：

```bash
uv run --project backend appstore-price serve    # 启动 HTTP 服务，默认 127.0.0.1:8000，接口文档在 /api/docs
uv run --project backend appstore-price scan "https://apps.apple.com/us/app/id6475594930" --regions us,gb,jp   # 查询并比价，结果以 JSON 输出到标准输出
uv run --project backend appstore-price scan 6475594930 --regions us,gb --format csv --output prices.csv      # 也可以导出 CSV
uv run --project backend python -I backend/scripts/poc/poc_probe.py analyze var/poc/raw   # 汇总已抓取的页面
uv run --project backend python backend/scripts/export_frontend_fixtures.py frontend/tests/e2e/fixtures   # 重新导出前端测试用的固定响应
openspec instructions specs --change <name> --json   # 取某个工件（proposal、design、specs、tasks）的模板与写作指令
openspec validate <name> --strict                          # 严格校验某个变更
```

- 服务与命令行都从仓库根目录启动：配置文件、地区清单与数据库的相对路径都相对于启动时的工作目录。
  `scan` 只是接口的客户端，要求 `serve` 已经在运行。
- 测试的临时文件写在 `backend/.pytest-tmp/`（已忽略）。系统临时目录里有一个无权访问的 `pytest-of-27114`，
  会让 pytest 默认的临时目录失效，所以不要把 `--basetemp` 改回去。`.pytest-tmp` 在每次 pytest 启动时
  都会被清空，**不要同时跑两个 pytest**，否则对方的临时库会打不开。
- 读取下载内容的 Python 进程必须用隔离模式 `-I`；`var/poc/` 下的原始页面不可信，也不要入库。
- 前端的开发服务器与端到端测试各占 4173、4174 两个端口（`playwright.config.ts`），不要同时跑两组。
  `pnpm test` 与开发服务器都会写 `frontend/.nuxt/`，也不要同时跑。

## 目录结构

- `backend/src/appstore_tracker/` — 后端包（src 布局，可安装）。依赖只能从上到下：`api` 与 `cli` 依赖其余全部，
  `service` 依赖 `storage`、`crawler`、`matching`、`exchange` 等，`storage` 依赖前面各层的数据类型，
  `crawler` 只依赖 `app_identity`、`domain`、`parser` 与 `config`，`parser` 与 `matching` 依赖 `pricing`。
  `api` 里只有 `runtime.py` 为了装配执行器才碰到 `crawler`，`service` 不依赖 `api`；做 I/O 的只有 `exchange`、
  `crawler`、`storage`、`service/executor.py` 和 `api/runtime.py`。根目录的 `__init__.py` 只有版本号
  - `domain.py` — 共用的状态枚举（地区状态、价格状态、归并方法、任务状态与阶段等）与页面状态到地区状态的对照表
  - `app_identity.py` — 应用识别：解析用户输入，构造不带 slug 的请求地址
  - `parser/` — 页面解析：`__init__.py` 是入口与结果模型，`_embedded.py` 读内嵌 JSON，`_dom.py` 是 DOM 回退
  - `pricing.py` — 价格标准化：价格文本变成十进制金额与 ISO 4217 货币
  - `exchange/` — 汇率：`__init__.py` 只做导出，`models.py` 是模型与提供方接口，`frankfurter.py` 是默认
    提供方，`service.py` 负责批量获取、缓存、合并与限流
  - `matching.py` — 商品匹配：名称标准化、地区内整理、三级归并、人工分组
  - `crawler/` — 抓取：`__init__.py` 只做导出，`limiter.py` 是闸门与可注入的时间源，`fetch.py` 是单个地区
    的抓取（构造地址、逐跳校验跳转、限制大小）与 iTunes Lookup，`availability.py` 把一次抓取的结果判成
    地区状态与证据
  - `service/` — 比价与执行：`__init__.py` 只做导出，`comparison.py` 是纯计算，`pipeline.py` 是离线链路
    入口，`executor.py` 是任务执行器（队列、调度、缓存、合并请求、生命周期、落库、指标），`versions.py`
    建立并保存比价版本（任务收尾、换算、重新归并共用一条落库路径），`results.py` 从固定的比价条目与
    地区记录重建归并结果，`exports.py` 是 CSV 与 JSON 导出（含公式注入防护）
  - `models.py` — 11 张表的 ORM 模型（需求文档 §8）
  - `storage/` — 持久化。`__init__.py` 只导出金额与时间的辅助函数；`amount.py` 是十进制金额与 UTC 时间
    两个列类型；`database.py` 是异步引擎、会话工厂与 SQLite 运行参数；`migrate.py` 是迁移入口；
    `repositories/` 里 `__init__.py` 把仓储聚在一起，`base.py` 是主键与时间的小工具，`catalog.py` 管应用、
    地区快照、商品与人工分组，`tasks.py` 管任务、采集记录与价格快照，`history.py` 管汇率批次与比价版本
  - `api/` — HTTP 接口，都在 `/api/v1` 之下：`app.py` 是应用入口（路由装配、生命周期、请求标识中间件），
    `runtime.py` 是运行时（装配、启动顺序、后台调度、关闭），`errors.py` 是错误信封与请求标识，
    `schemas.py` 是请求与响应模型，`inputs.py` 是参数校验，`dependencies.py` 是运行时与分页依赖，
    `views.py` 把领域对象整理成响应，`meta.py` 是地区、货币、汇率、存活与就绪、运行指标，`tasks.py` 是
    任务与比价结果的各个接口，`apps.py` 是应用信息与人工分组
  - `cli.py` — 命令行 `appstore-price`：`scan` 查询并比价，`serve` 启动服务。它只是接口的客户端
  - `format.py` — 对外输出的格式：金额与汇率是十进制字符串、百分比两位小数、时间是 ISO 8601 的 UTC
  - `config.py` — 配置加载：程序默认值 < YAML < 环境变量
  - `storefronts.py` — 商店地区清单
  - `_strict_yaml.py`、`_validation.py` — 共用的严格 YAML 读取与校验错误描述
- `backend/migrations/`、`backend/alembic.ini` — Alembic 迁移脚本与配置；`serve` 启动时自动升级到最新版本。
  最新的是 `0003`：价格快照从“完全不可改”变成“只允许回填一次首次匹配结论”
- `backend/tests/` — 测试；`fixtures/poc/` 是最小页面样例（Juno 覆盖清单上的 20 个地区），
  `page_factory.py` 是改写样例的测试工具，`db_factory.py` 在临时目录里建库、准备基础数据，并提供锚定在
  固定日期上的墙上时钟，`executor_factory.py` 是执行器的脚手架（虚拟时钟与模拟的 Apple 传输层），
  `api_factory.py` 是接口的脚手架（在进程内直接调用 ASGI 应用），`test_acceptance.py` 是验收用例，
  `test_acceptance_api.py` 是其中走 HTTP 接口与导出的部分
- `backend/scripts/poc/` — 验证脚本与样例裁剪脚本，不进入运行时代码
- `backend/scripts/export_frontend_fixtures.py` — 用接口测试的脚手架跑出各接口的真实响应，导出成前端测试用的
  固定响应（`frontend/tests/e2e/fixtures/`）。接口变了就重新导出
- `config/` — `settings.yaml`（运行参数，含 `api` 的监听地址与端口）、`storefronts.yaml`（地区清单）
- `frontend/` — 前端（Nuxt 3，源码根就是本目录，没有 `app/` 子目录）。`nuxt.config.ts` 里 `ssr: false`，
  开发代理把 `/api` 转到后端；`pnpm-workspace.yaml` 放行 esbuild 的构建脚本
  - `pages/` — 四个页面：`index.vue` 查询，`tasks/index.vue` 任务列表，`tasks/[taskId]/index.vue` 任务进度，
    `tasks/[taskId]/results.vue` 比价结果
  - `components/` — `AppSearchForm`、`StorefrontSelector`、`CurrencySelector`、`RecentTasks`、`TaskProgress`、
    `RegionStatusTable`、`AppSummary`、`ProductSelector`、`PriceSummary`、`PriceBarChart`、
    `PriceComparisonTable`、`PriceMatrix`、`UnmatchedProducts`、`ManualGroupDialog`、`ExchangeRateInfo`、`StatusTag`
  - `composables/` — `useApi`（接口调用与错误信封）、`useTaskPolling`（轮询）、`useComparison`（一个任务的比价
    数据）、`useCatalog`（地区清单与货币）、`useNarrowScreen`（是否手机宽度）
  - `stores/` — `preferences`（偏好）、`tasks`（最近查询），都只存标识，存到 `localStorage`
  - `types/api.ts` — 与后端响应模型一一对应的类型
  - `utils/` — 纯函数：`decimal`（十进制字符串的比较与排序）、`format`（金额与时间）、`labels`（状态文字与
    色调，唯一出处）、`api`（错误对象）
  - `tests/` — `unit`、`composables`、`stores`、`components`、`pages` 是 Vitest；`helpers/` 是假接口、挂载与
    固定响应的辅助；`e2e/` 是 Playwright 用例、假接口 `fake-api-server.mjs` 与固定响应 `fixtures/`
- `data/` — 默认的 SQLite 数据库位置 `data/appstore.db`（上级目录在迁移时自动建好），已忽略
- `docs/poc/m0-report.md` — M0 验证报告
- `openspec/changes/` — 7 个 P0 变更；`openspec/config.yaml` 是项目上下文
- `var/` — 原始抓取数据等本地产物，已忽略

## 架构边界与约定

- 配置项只在 `backend/src/appstore_tracker/config.py` 声明。未知键、越界值都在启动时报错，不要用默认值兜底，
  也不要绕过它另读环境变量。环境变量用 `APPSTORE_` 前缀加 `__` 分隔嵌套，例如
  `APPSTORE_CRAWLER__GLOBAL_CONCURRENCY`。
- 地区清单是候选名单：只有填写了 `verified_at` 的地区才能启用；“全部地区”只指已启用的地区。
- **测试不触网**：外部 HTTP 一律用模拟传输，Apple 页面用 `backend/tests/fixtures/poc/` 的样例。时间与休眠
  可以注入，执行器的测试默认用虚拟时钟（`crawler/limiter.py` 的 `VirtualTime`）推进，不等待真实时间；
  只有要实测并发与启动间隔的用例才用真实时钟。
- `apps.apple.com/robots.txt` 禁止 `/api/*`、`/v1/*`、`/includes/*`、`/WebObjects/*` 和搜索路径。
- 对 Apple 的请求只走 `TaskExecutor` 与 `crawler/`，别处不要自己发。在途许可只在请求即将发出时取得，
  排队、退避、冷却、解析与换算都不占许可；任务被取消或超时后不再为它发出任何请求。
- 任务执行是单进程的：在途上限与启动速率靠进程内的闸门保证，不要用多个 worker 启动。
- “地区不可用”只由证据判定：同一任务里别的地区拿到过页面，或者 iTunes Lookup 显示应用在参照地区存在、
  在目标地区为 0。404、403、429、超时本身都不是证据，404 没有佐证时是 `AVAILABILITY_UNKNOWN`。
- 金额一律用 `Decimal`，对外输出十进制字符串；只在展示时按货币的小数位舍入，排序与计算用未舍入值。
- 解析不了的不兜底：价格解析失败、货币未定、缺汇率都保留已知的部分，未知字段为 `None`，不填成零，
  也不按 1 换算。
- 页面不提供商品 ID。`product_id` 只能来自已验证的来源，不得从名称、顺序或链接推断。
- 人工分组与归并结果是不可变对象：修改分组返回版本号加一的新集合，重新归并不覆盖此前的结果。
- 改表先改 `models.py`，再补迁移脚本；`tests/test_migrations.py` 会核对两边完全一致。`alembic.ini` 必须
  保持纯 ASCII（Alembic 按系统区域编码读它），说明写在 `migrations/README`。
- 原始事实不可覆盖，由数据库触发器保证：价格快照、汇率、比价版本写入后不能改（价格快照只允许回填一次
  首次匹配结论），采集记录进入终态后事实字段冻结。要更正就写新记录或新版本，不要去找绕过触发器的办法。
- 仓储层的每个方法自带一个短事务。缓存命中只写一行 `crawl_results` 并用 `cache_source_id` 引用旧采集
  记录，不复制价格快照。
- 数据库里只读的查询不取写锁，写事务在进程内先进先出排队。“先读再按读到的结果写”必须放在
  `Database.transaction()` 里完成，任务的状态更是只许用 `TaskRepository.transition` 从预期的前一个
  状态改过去，不要直接 `update` 改状态。
- 同一 `(app_id, country_code, language)` 的并发抓取由执行器合并成一次对外请求，结果存进主导任务的地区
  记录，其余任务引用它。缓存判断与合并都在 `TaskExecutor._produce` 里，接口层只管提交、查询与取消。
- 人工分组以 `product_aliases` 表为唯一事实来源；地区清单以 `config/storefronts.yaml` 为事实来源，表里只是
  启动时同步的快照。映射版本号取各行的最大值，所以清空全部分组后它回到 0。
- HTTP 接口只做提交、查询、取消与读取已经落库的事实：任务一律经 `TaskExecutor.submit` 提交，接口层
  不自己发请求、不重新归并。比价结果从固定的比价版本读出（`service/results.py`），筛选、排序、分页
  交给纯计算；换算与重新归并只建立新版本，不改旧版本。
- 接口出错统一用错误信封（`code`、`message`、`request_id`、`retryable`），每个响应带 `X-Request-Id`。
  上游某地区失败通过地区状态与任务状态表达，接口不因此返回 500。容量不足返回 429 并带 `Retry-After`，
  不建任务记录；同一个幂等键换了参数返回 409。
- CSV 导出里来自页面的文本列要做公式注入防护（以 `=`、`+`、`-`、`@` 开头的前面加单引号），数值列不加；
  缺失的金额是空字段。JSON 导出保留原文。
- 命令行只是接口的客户端，不另开执行器，多开一个进程就绕开了在途上限与启动速率。退出码：0 成功，
  1 失败，2 参数错误，3 部分成功，4 服务端容量不足。
- 应用的日志走 `appstore_tracker` 记录器，由 `serve` 配置，不要挂到根记录器上：启动时的迁移会让
  Alembic 按 `alembic.ini` 重设根记录器，挂在根上的日志会丢。
- 测试里的墙上时钟锚定在固定日期（`db_factory.wall_clock`），汇率新旧的判断不依赖真实日期。接口测试
  在进程内直接调用 ASGI 应用，要先启动调度再建任务：调度启动时库里遗留的未完成任务会被标记为中断。
  进程内测试看不到真实服务器才有的问题（首次启动、日志配置），改了启动与命令行代码后要在仓库根目录
  用 `serve` 真实启动一次。
- 前端（`frontend/`）的约定：
  - 页面不抓取、不计算：金额、汇率、百分比、最低价与差价都直接取接口，不在页面里重算。金额全程是十进制
    字符串，要比较或排序时用 `utils/decimal.ts`，不经过浮点数；只有画柱状图的柱长才转成 `Number`。
  - 状态文字只在 `utils/labels.ts` 定义（地区状态、价格状态、任务状态、归并方法、地区分组），与接口的分类、
    CSV 的取值一一对应；颜色只是补充，不能只靠颜色。
  - 接口调用只走 `composables/useApi.ts`，错误统一整理成 `ApiError`（状态、错误码、消息、请求标识、能否重试、
    多久后重试），页面显示错误时带上请求标识。不自动重试：队列已满时按 `Retry-After` 让提交按钮倒计时。
  - 轮询在 `useTaskPolling`：2 秒一次，页面不可见时 10 秒，失败后间隔加倍最长 30 秒，任务进入终态就停；
    定时器用 `setTimeout` 串起来，上一次没回来不叠下一次。
  - 页面不横向溢出靠两件事：主内容区的宽度由外层容器决定（`assets/css/main.css` 的 `.page`），表格与矩阵放在
    `.scroll-x` 里自己滚。不要用 `overflow-x: hidden` 把溢出藏起来。手机上表格不渲染次要列，每列在手机上的
    次序与宽度写在 `PriceComparisonTable.vue` 的 `COLUMNS` 这一份定义里；只靠样式把格子藏起来的话，表格仍会
    为它们留出宽度。
  - Element Plus 的下拉框，输入框被选中的文字或占位文字盖住。给它起名字用 `aria-label` 或原生的 `label for`，
    `aria-labelledby` 不会传到输入框上。
  - 开发代理按挂载方式转发，会去掉 `/api` 前缀，所以 `nuxt.config.ts` 里代理目标写成带 `/api` 的地址，
    转发出去的路径与线上的 Nginx 一致。
  - 前端测试不触网：单元、组件与页面测试用 `tests/helpers/fakeApi.ts` 的假接口和 `tests/e2e/fixtures/` 的
    固定响应，每个用例用 `mountWithApi` 拿到干净的 Pinia；端到端测试由 Playwright 起假接口与开发服务器，
    页面经开发代理访问假接口。
  - 端到端用例操作 Element Plus 的控件要像真人那样：用 `openSelect` 点整个选择框，点复选框外层的标签；
    直接点输入框会被占位文字拦住，一直等到超时。等下载事件要先开始等、再点按钮。
  - 工具目录叫 `utils/`，不要叫 `lib/`（根目录的 `.gitignore` 里有 `lib/`）。
- 所有文档、规划工件与提交信息使用中文；代码标识符、状态枚举值与文件名保留原文。

## 变更工作流（OpenSpec）

本仓库使用 OpenSpec spec-driven 工作流，项目上下文见 `openspec/config.yaml`。进行功能变更时优先使用对应的
openspec 技能（位于 `.agents/skills/` 与 `.claude/skills/`，由 openspec CLI 安装、两处内容相同，已被 git 忽略）：

- 探索需求 / 梳理思路 → `openspec-explore`
- 补全或修订规划工件 → `openspec-propose`、`openspec-update-change`
- 实现变更任务 → `openspec-apply-change`
- 完成归档 → `openspec-archive-change`

任务必须带“验证：”判据；只有判据确实满足才把任务勾掉。不要在未走提案流程的情况下直接手改 `openspec/specs/`
下的主规格。

## 环境注意事项

- 平台：Windows（Git Bash shell）；路径和命令需兼容 Win32
- 出站 HTTP 经环境变量指定的本机代理（出口在美国），HTTPX 默认会读取它
- Git：当前分支 `dev`，另有 `master`；没有 `main` 分支，也未配置远程
- PyCharm 工程的内容根是 `backend/`，解释器是 `backend/.venv`
- Nuxt 的开发服务器默认监听 `localhost`，在这台机器上它只解析到 `::1`，而 Playwright 探测的是 `127.0.0.1`：
  `playwright.config.ts` 里因此写明了 `--host 127.0.0.1`。手动启动开发服务器给别的程序访问时也要这样写
- 执行过 `pnpm generate` 之后，第一次启动开发服务器会打印几条 `Pre-transform error: Failed to resolve import
  "#app-manifest"`。这是 Nuxt 上游的已知现象，只出现在日志里，页面与测试都不受影响
- 本机的运行环境会拦截 `/api/v1/metrics` 这个路径（浏览器访问得到 “Request Blocked”），在进程内调用是正常的
  200；这不是代码的问题
