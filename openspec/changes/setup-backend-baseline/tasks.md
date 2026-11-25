# Tasks

本变更建立后端骨架并完成 M0 技术可行性验证。第 2 组的验证脚本依赖第 1 组的后端环境；第 3 组的地区清单按第 2 组的验证结果填写；第 4 组汇总验证结论。

## 1. 后端骨架与配置加载

- [x] 1.1 在 `backend/` 建立可安装包：`pyproject.toml`（src 布局、Python >= 3.13、hatchling 构建）、`uv.lock`、pytest 与 ruff 配置，并移除根目录的 `main.py`、`pyproject.toml`、`uv.lock`、`test_main.http` 和旧虚拟环境；验证：在 `backend/` 下 `uv sync --locked` 成功，`uv run ruff check .` 与 `uv run pytest` 通过，`uv run python -c "import appstore_tracker; print(appstore_tracker.__version__)"` 输出版本号，根目录不再有上述脚手架文件。
- [x] 1.2 实现配置加载：默认值、YAML、环境变量三层覆盖，`APP_CONFIG` 定位，类型与范围校验，未知键报错，并提供 `config/settings.yaml`；验证：`uv run pytest tests/test_config.py` 通过，覆盖 app-configuration 规格的全部场景（三层覆盖、只存在默认值、显式路径不存在、约定文件不存在、取值越界、类型错误、枚举之外、配置文件未知键、环境变量未知键、环境变量非法值）。

## 2. 技术可行性验证

- [x] 2.1 编写验证脚本 `backend/scripts/poc/poc_probe.py`：`fetch` 子命令顺序请求、相邻请求启动间隔不少于 1 秒、手动处理重定向并把原始 HTML 与元数据写入 `var/poc/`（不入库），`analyze` 子命令提取内购条目、地区状态与价格文本；验证：对一个地区执行 `fetch` 后，输出目录包含 HTML 与元数据 JSON，元数据记录状态码、跳转链与请求时刻，两次请求的启动间隔不少于 1 秒；`analyze` 对该输出列出内购条目。
- [x] 2.2 POC-01、POC-02：用默认 HTTP 客户端身份获取 `6475594930` 在 US、TR、JP 的页面，并补充至少 2 个语言、订阅或价格格式不同的应用；验证：验证报告“POC-01/02”一节给出 HTTP 状态、内嵌 JSON 中内购条目的字段路径、各应用各地区提取到的条目数与样例。
- [x] 2.3 POC-03、POC-04：比较同一应用跨地区的内购条目有无稳定商品标识，并测试 `?l=` 参数对各地区的名称语言、价格格式和跳转的影响；验证：验证报告“POC-03/04”一节给出“有无稳定商品 ID”“`?l=` 是否生效”的明确结论及对照样例。
- [x] 2.4 POC-05：逐个探测候选地区的实际标价货币，并核对汇率提供方对这些货币的覆盖；验证：验证报告“POC-05”一节列出每个候选地区的可用性、观测货币与汇率覆盖结果。
- [x] 2.5 POC-06：复核 robots.txt 并核对 Apple 网站条款中关于自动访问的约定；验证：验证报告“POC-06”一节引用 robots.txt 的禁止路径与条款原文出处，给出合规结论。
- [x] 2.6 POC-07：对比可访问地区、疑似不可用地区和不存在应用的响应状态、跳转与页面特征；验证：验证报告“POC-07”一节给出可复现的判定规则，并说明无法区分的情形返回不确定。
- [x] 2.7 把允许入库的最小 HTML 测试片段或合成样例保存到 `backend/tests/fixtures/poc/`，每个样例附来源说明；验证：样例目录只含最小片段与说明文件，不含完整原始页面，`git status` 不显示 `var/poc/`。

## 3. 地区清单

- [x] 3.1 实现地区清单的加载、校验、全部地区口径与按代码查询；验证：`uv run pytest tests/test_storefronts.py` 通过，覆盖 storefront-catalog 规格的全部场景。
- [x] 3.2 新增 `config/storefronts.yaml`，按验证结果填写候选地区的中文名、英文名、默认货币、区域设置、分组、启用状态与验证日期；验证：用仓库自带配置加载清单成功，已启用地区与验证报告“POC-05”中确认可用的地区一致，未验证地区均为未启用。

## 4. 验证报告与项目文档

- [x] 4.1 编写 M0 验证报告 `docs/poc/m0-report.md`，含 POC-01～07 的结论、6 项待回填结论、解析样例、地区与货币清单、技术选型确认与已知限制；验证：报告中 6 项结论各有明确答案或明确的“未通过”，引用的样例路径与脚本命令真实存在。
- [x] 4.2 填写 `openspec/config.yaml` 的 `context` 与 `rules`：指向需求文档、工件使用中文、任务必须带“验证：”判据；验证：`openspec instructions proposal --change setup-backend-baseline --json` 的返回包含上述 `context` 与 `rules`。
- [x] 4.3 更新根目录 `AGENTS.md`，反映 `backend/` 布局、新命令与验证得出的约束；验证：按 `AGENTS.md` 列出的命令逐条执行成功。

## Workflow follow-up

- 合规说明：POC-06 的结论是 Apple 媒体服务条款禁止自动化抓取（App Store 在其适用范围内）。用户在知悉后于 2026-11-24 决定继续低频抓取；需求文档 §1.2 仍写着相反的约定，待用户更新。
- 提交本变更时，把需求文档 `reference/appstore-price-tracker-requirements-v1.1.md`、`AGENTS.md` 与 `openspec/changes/` 下的 7 个变更目录一并纳入版本控制。
- 审查通过后用 `openspec-archive-change` 归档本变更。
