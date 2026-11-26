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
- FastAPI、Pydantic、HTTPX、PyYAML；页面解析用 BeautifulSoup4 + lxml
- 数据库是 SQLite：SQLAlchemy 2（异步，aiosqlite）做数据访问，Alembic 管迁移
- 限速、退避、重试与合并请求用标准库 asyncio 实现，不引入 Tenacity、aiolimiter
- 包管理使用 **uv**（锁文件在 `backend/uv.lock`），不要用 pip 安装依赖
- 测试用 pytest，静态检查用 ruff

## 常用命令

在 `backend/` 下执行：

```bash
uv sync --locked                      # 安装/同步锁定依赖
uv add <package>                      # 添加依赖（勿用 pip）
uv run pytest                         # 全部测试
uv run pytest tests/test_config.py    # 运行单个测试文件
uv run pytest tests/test_acceptance.py    # 需求文档 §12.2 的验收用例（约 30 秒）
uv run ruff check .                   # 静态检查
uv run alembic heads                  # 列出迁移版本
uv run alembic -x database=sqlite:///data/appstore.db upgrade head   # 手工迁移某个库
```

在仓库根目录执行：

```bash
uv run --project backend python -I backend/scripts/poc/poc_probe.py analyze var/poc/raw   # 汇总已抓取的页面
openspec instructions specs --change <name> --json   # 取某个工件（proposal、design、specs、tasks）的模板与写作指令
openspec validate <name> --strict                          # 严格校验某个变更
```

- 测试的临时文件写在 `backend/.pytest-tmp/`（已忽略）。系统临时目录里有一个无权访问的 `pytest-of-27114`，
  会让 pytest 默认的临时目录失效，所以不要把 `--basetemp` 改回去。
- 读取下载内容的 Python 进程必须用隔离模式 `-I`；`var/poc/` 下的原始页面不可信，也不要入库。

## 目录结构

- `backend/src/appstore_tracker/` — 后端包（src 布局，可安装）。依赖只能从上到下：`service` 依赖其余全部，
  `storage` 依赖前面各层的数据类型，`crawler` 只依赖 `app_identity`、`domain`、`parser` 与 `config`，
  `parser` 与 `matching` 依赖 `pricing`；做 I/O 的只有 `exchange`、`crawler`、`storage` 和
  `service/executor.py`。根目录的 `__init__.py` 只有版本号
  - `domain.py` — 共用的状态枚举（地区状态、价格状态、归并方法等）与页面状态到地区状态的对照表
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
    入口，`executor.py` 是任务执行器（队列、调度、缓存、合并请求、生命周期、落库、指标）
  - `models.py` — 11 张表的 ORM 模型（需求文档 §8）
  - `storage/` — 持久化。`__init__.py` 只导出金额与时间的辅助函数；`amount.py` 是十进制金额与 UTC 时间
    两个列类型；`database.py` 是异步引擎、会话工厂与 SQLite 运行参数；`migrate.py` 是迁移入口；
    `repositories/` 里 `__init__.py` 把仓储聚在一起，`base.py` 是主键与时间的小工具，`catalog.py` 管应用、
    地区快照、商品与人工分组，`tasks.py` 管任务、采集记录与价格快照，`history.py` 管汇率批次与比价版本
  - `config.py` — 配置加载：程序默认值 < YAML < 环境变量
  - `storefronts.py` — 商店地区清单
  - `_strict_yaml.py`、`_validation.py` — 共用的严格 YAML 读取与校验错误描述
- `backend/migrations/`、`backend/alembic.ini` — Alembic 迁移脚本与配置；启动时自动升级到最新版本。
  最新的是 `0003`：价格快照从“完全不可改”变成“只允许回填一次首次匹配结论”
- `backend/tests/` — 测试；`fixtures/poc/` 是最小页面样例（Juno 覆盖清单上的 20 个地区），
  `page_factory.py` 是改写样例的测试工具，`db_factory.py` 在临时目录里建库并准备基础数据，
  `executor_factory.py` 是执行器的脚手架（虚拟时钟与模拟的 Apple 传输层），`test_acceptance.py` 是
  验收用例
- `backend/scripts/poc/` — 验证脚本与样例裁剪脚本，不进入运行时代码
- `config/` — `settings.yaml`（运行参数）、`storefronts.yaml`（地区清单）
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
  启动时同步的快照。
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
