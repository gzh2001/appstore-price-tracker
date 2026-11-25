## Why

仓库目前只有一个 FastAPI 脚手架，而需求基线 `reference/appstore-price-tracker-requirements-v1.1.md`（下称需求文档）的 M0 阶段要求先完成技术可行性验证再开发：公开页面能否取到内购数据、有无稳定商品 ID、自动访问是否合规，这些结论决定后续所有变更的范围。本变更把后端骨架、配置加载和地区清单与验证一并建起，它们既是验证的运行环境，也是后续 6 个变更的共同地基。

## What Changes

- 目录按需求文档 §11 落地：后端迁入 `backend/`（`pyproject.toml`、`uv.lock`、可安装包 `src/appstore_tracker/`、`tests/`），新增根目录 `config/`。根目录现有的 `main.py`、`pyproject.toml`、`uv.lock`、`test_main.http` 是脚手架，随之移除。
- 配置加载（需求文档 §11.2）：环境变量覆盖 YAML，YAML 覆盖程序默认值；关键配置缺失或非法时启动即报错，不静默降级。
- 地区清单（FR-02）：`config/storefronts.yaml` 维护可版本化的商店地区清单，含 `country_code`、`name_zh`、`name_en`、`default_currency`、`locale`、`enabled`、`group`、`verified_at`；“全部地区”指所有已启用地区，不宣称覆盖 Apple 全部商店。
- 技术可行性验证 POC-01～07（需求文档 §12.1）：以 `6475594930` 的 US、TR、JP、CN 页面为首批对象，补充其他语言、订阅和价格格式的应用；产出验证报告、可入库的最小 HTML 测试片段或合成样例、首批地区与货币清单、技术选型确认。
- 填写 `openspec/config.yaml` 的 `context` 与 `rules`：指向需求文档、工件使用中文、tasks 每项带“验证：”判据。
- 把需求文档纳入版本控制，并更新根目录 `AGENTS.md` 以反映新目录与命令。

验证阶段需要给后续变更留下明确结论的 6 件事：

| 结论 | 影响的变更 |
| --- | --- |
| 内购数据取自页面内嵌 JSON 还是 DOM，字段路径为何 | [add-comparison-core](../add-comparison-core/proposal.md) |
| 页面是否提供跨地区稳定的商品 ID | [add-comparison-core](../add-comparison-core/proposal.md) |
| `?l=` 参数能否统一页面语言，价格格式是否随之变化 | [add-comparison-core](../add-comparison-core/proposal.md) |
| 首批地区的实际标价货币，以及汇率提供方的覆盖范围 | [add-comparison-core](../add-comparison-core/proposal.md) |
| 自动访问的合规结论（robots.txt 与网站条款） | [add-crawl-task-executor](../add-crawl-task-executor/proposal.md) |
| 应用在目标地区不可用时的可复现判定规则 | [add-crawl-task-executor](../add-crawl-task-executor/proposal.md) |

合规红线：探索时（2026-11-24）抓到的 `apps.apple.com/robots.txt` 禁止 `/api/*`、`/v1/*`、`/includes/*`、`/WebObjects/*` 和搜索路径，数据只能取自应用页面 HTML 本身（含内嵌数据），POC-06 需复核。若合法的公开数据采集整体不可行，按需求文档 §12.1 停止并调整产品范围，后续变更不启动。

## Capabilities

### New Capabilities

- `storefront-catalog`: 商店地区清单的加载、校验与“全部地区”口径。
- `app-configuration`: 配置的加载优先级与启动校验。

### Modified Capabilities

无；主规格为空。

## Impact

- 新增 `backend/`、`config/` 和验证脚本（仅供验证，不进入运行时代码）；删除根目录 4 个脚手架文件。
- 无前置变更。Python 版本沿用仓库现有的 `>=3.13`；需求文档 §4.1 写的是 3.12，不降级。
- 验收对应需求文档 §13 的 M0 行：验证报告、解析样例、地区与货币清单、技术选型确认齐全，上表 6 项结论均有明确答案或明确的“未通过”。
- 待定：`NO_IAP` 与 `PRODUCT_UNAVAILABLE` 要求的“明确证据”公开页面是否给得出。给不出时，这两个状态在 P0 只作保留值，需在验证报告中写明。
