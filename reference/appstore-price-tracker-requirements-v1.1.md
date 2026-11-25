# App Store 全球内购价格查询与比价平台需求规格说明书

| 项目 | 内容 |
| --- | --- |
| 项目名称 | App Store IAP Price Tracker |
| 文档版本 | v1.1 |
| 文档状态 | 更新需求基线 |
| 项目类型 | Web 应用 + REST API + CLI |
| 目标用户 | App Store 跨地区价格查询用户、价格研究人员、个人及平台维护者 |
| 默认显示语言 | 简体中文 |
| 默认目标货币 | CNY（人民币，可切换） |
| 部署方式 | Docker Compose，支持本地及自托管服务器部署 |

> 本文定义产品需求、技术设计约束、前后端交互及验收标准。文中 API 响应、价格、汇率、页面布局均为设计示例，不代表 Apple 当前实际售价或实时汇率。Apple 页面结构、商品标识、商店覆盖范围与汇率服务能力需通过技术验证确认。

> v1.1 变更：新增 FR-17 有界并发与任务调度、FR-18 地区及商品可售性处理；同步更新前端、API、存储、缓存及验收标准。

## 1. 项目背景与目标

App Store 中同一应用的内购商品可能在不同国家或地区采用不同货币和定价。用户需要手动切换商店地区、查找内购列表、识别对应商品并计算汇率，操作繁琐且容易出错。

本项目通过抓取 Apple App Store 公开网页中的 `In-App Purchases` 信息，批量获取不同地区的商品价格，识别同一商品，统一转换至指定货币，并提供可视化比较、查询任务管理、历史价格查询和数据导出能力。

### 1.1 建设目标

1. 支持输入 App Store URL 或数字 App ID，自动识别应用。
2. 支持单地区、指定地区集合以及全部已配置 Apple 商店地区的查询。
3. 自动提取公开页面显示的内购项目、原始价格及货币。
4. 通过汇率 API 将价格转换为统一目标货币，支持动态切换。
5. 提供按商品和地区进行价格比较、排序、差价计算和最低价展示的 Web 界面。
6. 支持异步抓取、进度查询、失败重试、缓存及结果导出。
7. 支持持久化原始价格、汇率及采集记录，为后续历史趋势、收藏和降价提醒提供基础。
8. 支持独立 CLI 调用及 REST API 集成，无需依赖前端完成核心查询。

### 1.2 项目边界

- 仅处理公开 App Store 网页展示的数据，不要求用户提供 Apple ID、密码或登录凭证。
- 不负责购买商品、切换 Apple ID 地区、模拟支付、调用私有购买接口或绕过访问控制。
- 不保证获得完整 StoreKit 商品目录、应用内专属优惠、个性化价格及所有订阅方案。
- 不保证不同地区同名商品一定具有相同权益；不确定的匹配关系必须明确标识。
- 折算结果为公开标价的参考换算，不包含可能存在的税费差异、手续费及礼品卡实际购入成本。
- 遵守适用的 Apple 网站条款、robots.txt 和访问限制；如果自动化访问不被允许，则停止对应采集方式。

## 2. 功能范围及优先级

| 优先级 | 定义 |
| --- | --- |
| P0 | MVP 必须实现，缺失则无法完成核心比价流程 |
| P1 | 第一正式版本增强功能 |
| P2 | 后续规划功能，不阻塞首期交付 |

| 编号 | 功能 | 优先级 |
| --- | --- | --- |
| FR-01 | App Store URL / App ID 识别 | P0 |
| FR-02 | 地区配置及地区选择 | P0 |
| FR-03 | 多地区异步抓取与内购解析 | P0 |
| FR-04 | 价格、货币及金额标准化 | P0 |
| FR-05 | 汇率获取、缓存及货币转换 | P0 |
| FR-06 | 跨地区商品匹配及未匹配提示 | P0 |
| FR-07 | 比价结果、筛选、排序、差价展示 | P0 |
| FR-08 | 查询任务进度、部分成功及失败重试 | P0 |
| FR-09 | Web 前端及 REST API | P0 |
| FR-10 | CLI 查询与 JSON/CSV 输出 | P0 |
| FR-11 | SQLite 数据持久化及缓存 | P0 |
| FR-12 | 人工商品别名映射与纠正 | P1 |
| FR-13 | 历史查询、价格趋势及 Excel 导出 | P1 |
| FR-14 | 应用收藏、定时扫描及降价提醒 | P2 |
| FR-15 | 礼品卡成本及实际支付成本估算 | P2 |
| FR-16 | 多用户、账户权限与 PostgreSQL 扩展 | P2 |
| FR-17 | 全局与任务级并发限制、队列、限速及退避 | P0 |
| FR-18 | 地区应用不可用与商品未展示的识别、展示和负缓存 | P0 |

## 3. 术语与核心规则

| 术语 | 说明 |
| --- | --- |
| App ID | App Store 应用的数字标识，如 `6475594930`，以字符串保存 |
| Storefront | Apple App Store 国家或地区商店，如 `us`、`tr`、`jp` |
| IAP | In-App Purchase，应用内购买项目 |
| 本地价格 | 页面所显示的原始货币及金额 |
| 目标货币 | 用户选择的统一比价货币，如 CNY、USD、JPY |
| 价格快照 | 某次采集时获得的不可变原始价格记录 |
| 汇率批次 | 一组用于同一次比价的汇率数据，包含各货币汇率日期 |
| 标准商品 | 经可靠 ID 或明确匹配规则归并的跨地区商品 |
| 未匹配商品 | 无法可靠归并的地区商品，不参加跨商品混合排名 |

**核心规则：** 地区与货币不是一一对应关系；价格缺失不是零元；解析失败不是没有内购；商品未匹配不是商品下架；汇率缺失不能按 1 换算；不同采集时间的标价不能伪装为同一时间采集的数据。

## 4. 系统总体架构

### 4.1 技术选型

| 层级 | 推荐技术 | 说明 |
| --- | --- | --- |
| 前端 | Vue 3 / Nuxt 3、TypeScript | 采用 Nuxt 3，首期使用 SPA 或客户端渲染模式 |
| UI 组件 | Element Plus | 表格、筛选器、对话框、分页、进度条 |
| 前端状态 | Pinia、Nuxt composables | 查询条件、任务状态及展示偏好 |
| 图表 | Apache ECharts | 地区价格横向柱状图、历史趋势图 |
| 后端 | Python 3.12、FastAPI、Pydantic | REST API、参数校验、业务编排 |
| HTTP 客户端 | HTTPX、asyncio | 复用异步客户端与连接池 |
| 页面解析 | BeautifulSoup4、lxml、JSON | 优先结构化数据，DOM 解析作为回退 |
| 浏览器回退 | Playwright（可选） | 仅在验证有必要且允许时启用 |
| 数值处理 | Decimal、Babel | 金额精度与地区数字格式解析 |
| 重试与限速 | Tenacity、aiolimiter | 有界重试、全局限速 |
| ORM / 迁移 | SQLAlchemy 2、Alembic | 数据访问及版本化数据库迁移 |
| 数据库 | SQLite（首期）、PostgreSQL（扩展） | 本地持久化，后续支持多实例 |
| 汇率 | Frankfurter V2（首选）、可插拔 Provider | 实际货币覆盖需验证 |
| CLI | Typer、Rich | 查询、比价和导出 |
| 项目依赖 | uv、pnpm | Python 与前端锁文件管理 |
| 部署 | Docker Compose、Nginx（可选） | 同源代理、TLS、持久化目录 |

### 4.2 逻辑架构

```mermaid
flowchart TD
    U[Web 用户] --> FE[Nuxt 前端]
    C[CLI / 外部系统] --> API[FastAPI REST API]
    FE --> API
    API --> S[查询与比价服务]
    S --> J[任务调度器]
    J --> R[地区配置与抓取引擎]
    R --> A[Apple 公开 App Store 网页]
    R --> P[JSON / DOM 解析器]
    P --> M[价格标准化与商品匹配]
    M --> D[(SQLite / PostgreSQL)]
    S --> E[汇率服务]
    E --> F[汇率 API]
    E --> D
    S --> D
    S --> X[价格排序与导出]
    X --> API
```

首期可使用单个后端进程中的异步任务执行器与数据库任务记录，不强制引入 Redis、Celery 或独立浏览器服务。应限制全局抓取并发，不能为每个 API 请求无限创建任务。服务重启后，将未完成任务标记为中断或按明确策略恢复，避免出现永久运行中的任务。扩展至多进程或多实例时，应引入共享队列、任务租约及分布式限速。

### 4.3 核心业务流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as 前端
    participant B as 后端
    participant A as Apple App Store
    participant E as 汇率服务
    participant D as 数据库
    U->>F: 输入 URL / App ID，选择地区和货币
    F->>B: 创建查询任务
    B->>D: 保存任务
    B-->>F: 202 + task_id
    par 多地区受限并发抓取
        B->>A: 请求各地区页面
        A-->>B: HTML / 结构化数据
        B->>D: 保存地区状态与原始快照
    and 前端轮询任务
        F->>B: 查询任务进度
        B-->>F: 返回已完成地区及异常
    end
    B->>B: 标准化价格并匹配商品
    B->>E: 批量获取所需汇率
    E-->>B: 汇率及对应日期
    B->>D: 保存汇率批次与结果
    F->>B: 获取比价结果
    B-->>F: 商品、地区、折算价格及状态
    F-->>U: 展示最低价、图表及明细
```

## 5. 后端功能需求

### 5.1 FR-01 应用识别

- 支持完整 URL：`https://apps.apple.com/tr/app/juno-new-origins/id6475594930`。
- 支持省略 slug 的 URL：`https://apps.apple.com/us/app/id6475594930`。
- 支持直接输入 `6475594930`，允许去除首尾空白。
- 从 URL 中提取 App ID、原地区及可选 slug；地区选择默认可参考 URL 原地区，但不限制查询范围。
- 仅接受合法数字 App ID 与明确允许的 `https://apps.apple.com/` 域名；禁止将用户输入的任意 URL 直接作为服务端请求地址。
- 由服务端重新构造标准请求 URL，并校验重定向目标域名、地区及 App ID；拒绝不符合允许列表的目标。
- 获取应用名称、开发者、图标及源链接（若公开页面或合法辅助接口可用）。应用元数据缺失不应自动导致已获取的有效价格丢失。

### 5.2 FR-02 地区管理

维护可版本化的商店地区清单，依据 Apple 官方可用地区资料及实际页面验证更新，不直接遍历所有 ISO 3166 国家代码。

每个配置项包括：`country_code`、`name_zh`、`name_en`、`default_currency`、`locale`、`enabled`、`group`、`verified_at`。可选配置商店支持的语言及货币例外。

首期建议配置并验证：中国大陆、中国香港、中国台湾、美国、日本、韩国、土耳其、印度、巴西、印度尼西亚、越南、菲律宾、马来西亚、泰国、巴基斯坦、英国、德国、俄罗斯、乌克兰、澳大利亚等。此名单为候选地区，是否可用、实际标价货币均以验证为准。全部地区模式表示扫描所有已启用且允许采集的地区，不应宣称覆盖 Apple 所有商店，除非已经逐一验证。

```yaml
storefronts:
  us:
    name_zh: 美国
    default_currency: USD
    locale: en_US
    group: americas
    enabled: true
  tr:
    name_zh: 土耳其
    default_currency: TRY
    locale: tr_TR
    group: europe_asia
    enabled: true
  jp:
    name_zh: 日本
    default_currency: JPY
    locale: ja_JP
    group: asia
    enabled: true
```

### 5.3 FR-03 抓取引擎与解析器

请求地址由地区与 App ID 构造：`https://apps.apple.com/{country}/app/id{app_id}`。可尝试 `?l=en` 统一页面语言，但不能将其视为固定价格格式或商品名称的保证。

解析策略按以下顺序执行：

1. 检查 HTML 内嵌结构化 JSON，若可获得稳定商品 ID、数值价格和 ISO 货币代码，则优先使用。
2. 从公开 HTML DOM 中定位内购区域，解析名称及价格文本，支持语言变化和结构变化。
3. 若 HTTP 方式无法获取且符合访问规则，按需启用 Playwright 回退；默认关闭。

每个解析器实现相同的输入输出契约，记录解析器版本和数据来源，避免将 UI 样式类名或不可验证的私有接口作为唯一依赖。iTunes Lookup API 可辅助查询应用元数据，但不作为第三方内购目录来源；App Store Connect API 不作为任意第三方应用的内购查询方案。

技术验证阶段可研究 `apple-appstore-metadata-extractor` 和 `omkarcloud/apple-app-store-scraper` 的源码及许可证。第三方库是否采用，取决于目标页面解析成功率、数据契约、维护状态和依赖风险；核心业务不应强耦合某个第三方库的内部结构。

每条采集结果至少保留：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| app_id | string | 应用 ID |
| country_code | string | 实际验证后的商店地区 |
| local_name | string | 页面展示的商品名称 |
| apple_product_id | string / null | 页面提供且已验证稳定的商品标识，否则为空 |
| raw_price | string | 原始价格文本 |
| amount | decimal / null | 标准化金额 |
| currency | string / null | ISO 4217 货币代码 |
| source_url | string | 采集来源 |
| collected_at | datetime | 实际采集时间（UTC） |
| parser_version | string | 解析器版本 |
| parse_status | enum | 解析结果与异常 |

页面可能仅展示部分商品。成功结果应标记数据范围为 `public_page`；若能检测到部分解析失败，则单独记录。不得将公开列表数量描述为应用全部内购数量。

#### 地区可用性判定（FR-18）

可用性按 App ID + 地区独立判定，不能因输入 URL 所在地区不可用就终止其他地区的扫描。原地区仅用于构造请求和辅助识别应用；应从任一成功地区补充应用元数据。

| 请求或页面证据 | 地区状态 | 处理 |
| --- | --- | --- |
| 目标应用和地区均经验证，取得有效内购 | SUCCESS | 正常解析及比价 |
| Apple 明确提示该应用在目标地区不可用，且能关联请求 App ID 和地区 | UNAVAILABLE | 不重试，保存证据；其他地区继续 |
| 404/410，且经已验证的 Apple 不可用响应特征或合法辅助查询确认 | UNAVAILABLE | 负缓存；不将任意 404/410 直接认作下架 |
| 404/410 但没有明确可用性证据 | AVAILABILITY_UNKNOWN | 不确定；不宣称未上架，可手动重新验证 |
| 跳转到其他地区、其他 App 或通用商店页 | REGION_MISMATCH | 不使用目标以外地区的价格；如另有明确不可用证据才可判为 UNAVAILABLE |
| 应用正常存在且明确无内购 | NO_IAP | 正常业务结果，非抓取错误 |
| 应用存在但没有观察到内购列表 | NOT_LISTED | 展示“内购未展示”，不推断真实不可售 |
| 403、429、5xx、超时、验证码或解析失败 | 对应错误状态 | 不作为应用未上架的证据 |

`UNAVAILABLE` 表示当前目标商店不可用，不区分从未上架、已下架或其他商业原因，除非另有可信证据。对确有证据的应用不可用结果，保存 `availability_reason`、`evidence_type`、HTTP 状态、请求 URL、最终 URL、判定时间和解析器版本；不可用地区不创建虚假商品或价格快照，不请求该地区专属汇率（若其他有效地区使用同币种则仍可获取）。

**案例：Juno: New Origins（6475594930）**：土耳其 URL 为 `https://apps.apple.com/tr/app/juno-new-origins/id6475594930`，中国大陆测试 URL 为 `https://apps.apple.com/cn/app/juno-new-origins/id6475594930`。将 CN 未上架作为模拟验收场景；真实运行根据证据判定，若仅访问失败则保留不确定或错误状态，不写死此 App 的地区可用性。当前网页验证仅确认 TR 页面可访问，CN 页面未能通过查询工具访问，不能单凭此认定国区未上架。

#### 单个内购商品的地区状态

地区抓取状态与商品状态必须分开建模。每个请求地区对当前选中标准商品返回一个状态，优先使用地区状态，其次使用可靠商品匹配与价格状态：

| 商品价格状态 | 说明 | 参加排名 |
| --- | --- | --- |
| VALID | 商品可靠匹配且有有效原价与汇率 | 是 |
| APP_UNAVAILABLE | 应用在该地区确认不可用 | 否 |
| NO_IAP | 应用明确无内购 | 否 |
| PRODUCT_UNAVAILABLE | 有明确、可核验的商品在该区不可购买证据 | 否 |
| PRODUCT_NOT_LISTED | 应用可用且成功解析公开列表，但未观察到该商品；没有完整目录保证 | 否 |
| UNKNOWN | 地区可用性不明、列表未展示或部分解析导致无法确认 | 否 |
| UNMATCHED | 存在可能对应的商品但无法可靠匹配 | 否 |
| PARSE_ERROR / FX_UNAVAILABLE | 价格解析失败 / 汇率缺失 | 否 |
| FETCH_FAILED / PENDING / CANCELLED | 地区抓取失败 / 尚未完成 / 已取消 | 否 |

只有明确的商品级不可售证据才能使用 `PRODUCT_UNAVAILABLE`；仅列表中缺少该商品使用 `PRODUCT_NOT_LISTED`（若匹配存在歧义则使用 `UNMATCHED`）。价格字段未知时统一 `null`，禁止填 0；汇率缺失仍保留有效本地金额。部分解析时，已可靠获取的商品仍可比价，缺失商品标记 `UNKNOWN`。

### 5.4 FR-04 价格及货币标准化

- 金额使用 `Decimal`，禁止使用二进制浮点数作为核心价格计算依据；JSON 金额采用十进制字符串，数据库使用精确数值类型或无损十进制文本（SQLite）。
- 优先使用结构化数值及可信货币代码；否则根据页面实际语言、价格格式、货币符号及已验证地区配置解析。
- 支持 Unicode 空格、窄不换行空格、千位分隔符、小数逗号及前后置货币符号。
- Babel 用于解析数字部分；货币符号及多义币种需独立识别。若 `¥`、`$` 等符号存在歧义且无法可靠消解，标记为待解析。
- 地区配置中的默认货币仅作为有验证依据的回退；与页面明确货币冲突时记录异常并优先可信页面数据。

| 价格文本（测试样例） | 标准金额 | 货币 |
| --- | --- | --- |
| `$0.99`（US） | `0.99` | USD |
| `₺49,99` | `49.99` | TRY |
| `¥150`（JP） | `150` | JPY |
| `1,99 €` | `1.99` | EUR |
| `R$ 19,90` | `19.90` | BRL |
| `Rp 15.000` | `15000` | IDR |
| `₩6,600` | `6600` | KRW |
| `99.000 ₫` | `99000` | VND |

上述仅为解析测试样例，不是当前商品价格。无法识别的金额不参与价格排名，原始文本仍需保留。

### 5.5 FR-05 汇率模块

首选 Frankfurter V2，使用 Provider 抽象支持替换汇率来源及自托管。正式采用前应确认目标货币、地区货币、历史日期、服务限额和许可证条件。

请求示例：

```http
GET https://api.frankfurter.dev/v2/rates?base=CNY&quotes=USD,JPY,TRY,HKD,INR
```

若返回 `base=CNY`、`quote=JPY`、`rate=21.5`，含义为 1 CNY = 21.5 JPY（示例值）。折算公式：

```text
目标货币金额 = 当地金额 / rate(target_currency -> local_currency)
同币种金额 = 当地金额
较最低价涨幅 = (当前折算金额 / 最低折算金额 - 1) × 100%
较基准地区节省比例 = (基准折算金额 - 当前折算金额) / 基准折算金额 × 100%
```

- 每个任务按不同本地货币集合批量获取汇率，不按商品逐条请求。
- 缓存键至少包含 Provider、基准货币、报价货币及日期或查询模式。默认缓存 TTL 为 6 小时，可配置。
- 同一次比价绑定一个汇率批次，保留每种货币的实际有效日期；日期不一致时必须提示，不能把它们显示为统一的实际汇率日期。
- 只接受正数、有限且可解析的汇率；同币种固定使用 1。
- 汇率缺失时保留本地价格，并标记 `FX_UNAVAILABLE`。若使用过期汇率，必须提示实际日期和过期状态，并受配置的最大过期时间限制。
- 使用未舍入的折算值排序与计算差价，展示时按目标货币的小数位规则舍入；零价格基准不计算除法百分比。
- 历史视图默认使用当次采集保存的汇率；切换为当前汇率重算时必须明确标识，不覆盖原历史数据。
- 切换目标货币仅触发汇率换算，不重新抓取 App Store，除非用户主动刷新价格。

### 5.6 FR-06 商品匹配

| 优先级 | 匹配策略 | 处理要求 |
| --- | --- | --- |
| 1 | 已验证稳定的 Apple 商品 ID | 自动匹配；不得假设页面一定提供 |
| 2 | 已审核的人工商品映射 | 自动匹配；保留版本与来源 |
| 3 | 唯一且无冲突的原名或标准化名称 | 可自动归并为名称匹配，明确标注依据；并非权益已验证 |
| 4 | 多语言翻译、模糊或语义相似度 | 仅作为人工确认候选，后续扩展 |
| 5 | 商品顺序或价格相近 | 不作为自动匹配依据 |

名称标准化可包含 Unicode NFKC、大小写折叠、首尾及连续空白处理，不删除可能表示订阅周期、套餐级别、数量和权益的关键内容。同一地区存在重复名称、相互冲突的商品 ID、周期或数量时，不自动合并。不同应用之间不得匹配商品。

匹配结果记录 `match_method`、`match_status`、`mapping_version` 及可选置信度。首期允许基于无冲突的名称匹配开展参考比价，但在 UI 中明确区分“ID 匹配”“名称匹配”“人工确认”“未匹配”。未匹配数据独立显示，不混入已匹配商品排名。人工纠正不删除原始采集数据。

```yaml
app_id: '6475594930'
products:
  example_remove_ads:
    aliases:
      en: ['Remove Ads']
      zh: ['移除广告']
      ja: ['広告を削除']
```

以上为映射配置示意，实际别名需要验证后维护。

### 5.7 FR-07 比价服务

- 按标准商品独立比较地区价格；默认按统一货币折算价升序。
- 支持按地区、当地货币、抓取状态、匹配状态、价格范围筛选。
- 提供最低价、最高价、差额、较最低价涨幅及与用户指定基准地区的差异。
- 最低价只在本次任务选定范围内、具有有效价格与汇率且完成匹配的地区中计算；并列最低价全部标识。
- 必须返回有效比价地区数、请求地区数、失败或缺失地区数，不以局部结果宣称全球最低。
- 商品未展示、价格解析失败、未匹配及汇率缺失均用不同状态表示。
- 支持结果快照固定、历史复查与原始 App Store 页面跳转。

### 5.8 FR-08 任务管理与缓存

任务提交后立即返回任务 ID，抓取在受控任务执行器中完成。前端可轮询进度，首期不要求 WebSocket；P1 可增加 SSE。

任务状态：`QUEUED`、`RUNNING`、`SUCCEEDED`、`PARTIAL_SUCCESS`、`FAILED`、`CANCELLED`、`INTERRUPTED`。抓取阶段可独立记录 `FETCHING`、`PARSING`、`MATCHING`、`CONVERTING`。

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING
    QUEUED --> CANCELLED
    RUNNING --> SUCCEEDED
    RUNNING --> PARTIAL_SUCCESS
    RUNNING --> FAILED
    RUNNING --> CANCELLED
    RUNNING --> INTERRUPTED
    SUCCEEDED --> [*]
    PARTIAL_SUCCESS --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
    INTERRUPTED --> [*]
```

任务成功表示所选地区均获得可判定结果（包括明确无内购、不可用或成功解析公开列表），且有价格的地区完成必要转换；部分成功表示至少存在一个可判定地区但还有抓取、解析、可用性不明或换算异常；没有可判定结果时为失败。全部地区均明确不可用时仍为 SUCCEEDED，结果标记 `NO_COMPARABLE_PRICES`，不是系统故障。商品未展示本身不是抓取失败。取消采取协作式处理：停止调度新请求，允许在途请求完成或安全取消，保留已采集数据。重试失败地区时创建关联原任务的新任务或结果版本，不篡改原始快照。

| 地区状态 | 含义 |
| --- | --- |
| PENDING / FETCHING | 等待调度或正在请求 |
| RETRY_WAIT | 等待退避结束或上游冷却，非终态 |
| SUCCESS | 获得有效的公开内购列表 |
| PARTIAL_PARSE | 部分条目解析失败，其余可用 |
| NO_IAP | 有充分证据确认页面明确无内购 |
| NOT_LISTED | 未观察到内购区域，不能确认是否存在内购 |
| UNAVAILABLE | 有充分证据确认应用在该地区不可用，正常终态 |
| AVAILABILITY_UNKNOWN | 404/410 等响应不足以确认地区可用性 |
| REGION_MISMATCH | 最终页面地区或应用 ID 不符合预期 |
| RATE_LIMITED | 上游限流，重试预算耗尽 |
| ACCESS_DENIED | 访问被拒绝，停止相应重试 |
| PARSE_ERROR | 页面结构异常或无法解析 |
| NETWORK_ERROR | 网络、TLS、超时等异常 |
| CANCELLED | 地区任务被取消 |

汇率与商品匹配状态独立于抓取状态，不用 `FX_UNAVAILABLE` 覆盖已成功抓取的地区状态。进度以已进入终态的地区数量 / 请求地区数量计算，完成地区抓取后仍需展示汇率与结果整理阶段。

初始运行参数（非 Apple 官方限额）：

```yaml
crawler:
  global_concurrency: 5       # 全服务 Apple 在途请求数
  per_task_concurrency: 3     # 单任务 Apple 在途请求数
  requests_per_second: 2      # 全服务 Apple 请求启动速率
  max_active_tasks: 3         # 同时 RUNNING 的任务数
  max_queued_tasks: 30        # 等待任务数，不含运行任务
  max_regions_per_task: 200
  max_pending_regions: 1000  # 已接收未终态地区的全局上限
  max_redirects: 5
  retry_max_delay_seconds: 120
  task_timeout_seconds: 900
  timeout_seconds: 20
  max_retries: 3          # 不含首次请求
  retry_backoff_seconds: 2
  cache_ttl_seconds: 3600
  unavailable_cache_ttl_seconds: 21600
  unknown_cache_ttl_seconds: 0
  max_response_bytes: 10485760
  playwright_enabled: false
exchange:
  provider: frankfurter
  target_currency: CNY
  cache_ttl_seconds: 21600
storage:
  type: sqlite
  database: data/appstore.db
```

- 全局共享并发与速率限制，包括重试和多个查询任务；尊重 `Retry-After`，采用指数退避及随机抖动。
- 网络超时、429、部分 5xx 可有限重试；明确不可用、403 或策略拒绝不盲目重试，不通过切换身份或代理绕过限制。
- 价格缓存键包含 App ID、地区、语言策略及解析器版本；命中缓存时展示实际采集时间，不将读取缓存时间写为新的采集时间。
- 相同条件的并行抓取可复用在途任务或已完成缓存；强制刷新仍受全局限速约束。
- 结果分页、筛选和排序尽量在服务端完成；不为查看历史结果而重新访问 Apple。

### 5.9 FR-17 并发限制与任务调度（P0）

所有限制均为系统初始默认值，并非 Apple 官方配额。管理员可修改配置，普通用户不能通过 API 提高上限。

| 层级 | 默认值 | 约束 |
| --- | --- | --- |
| 全局在途 Apple HTTP 请求 | 5 | 所有任务、元数据、回退及重试共享 |
| 单任务在途 Apple HTTP 请求 | 3 | 防止全地区任务独占资源 |
| 全局请求启动速率 | 2 次/秒 | 默认间隔至少 500 ms，不允许初始突发；每次重试及重定向均计入 |
| 同时运行任务 | 3 | 超出进入 FIFO 等待队列 |
| 等待任务数 | 30 | 超出返回 429 + Retry-After，不创建无界任务 |
| 单任务地区数 / 全局待处理地区数 | 200 / 1000 | 提交时去重并原子校验容量，超限分别返回 422 / 429 |
| 单次请求 / 任务执行超时 | 20 秒 / 900 秒 | 任务执行超时从 RUNNING 开始计算，可配置 |
| 重试次数 | 最多 3 次 | 不含首次；每次均经过限速器与并发控制 |
| 汇率服务在途请求 | 2 | 独立连接及限流池；相同汇率批次合并请求 |

调度实现：单后端进程、共享 HTTPX AsyncClient、固定数量的 worker 与有界队列。采用按任务轮询的公平调度，任务队列 FIFO；每轮从有配额的任务取一个地区，避免一个全球任务阻塞其他短任务。只在请求即将发出时协调取得全局与任务级许可和速率许可，响应读取完成或异常后在 `finally` 释放；等待队列、退避、解析和汇率转换不占用 Apple HTTP 在途许可。每次重定向须重新检查 URL 并取得速率许可，禁止客户端自动跟随未经校验的跳转。连接池上限不得大于全局请求上限。默认关闭浏览器回退；若启用，必须同样执行可控请求预算，否则不允许投入生产。

```mermaid
flowchart TD
    A[提交任务] --> B{队列及地区容量检查}
    B -->|超限| C[HTTP 429 或 422]
    B -->|接受| D[有界 FIFO 任务队列]
    D --> E[最多 3 个运行任务]
    E --> F[按任务轮询地区]
    F --> G{缓存或在途复用}
    G -->|命中| H[复用结果]
    G -->|未命中| I[共享并发与速率调度器]
    I --> J[Apple HTTP 请求]
    J --> K{结果判定}
    K -->|可重试异常| L[退避等待 不占在途许可]
    L --> I
    K -->|终态| H
    H --> M[保存地区结果与更新进度]
```

- 429 尊重 `Retry-After`（秒数或 HTTP 日期），对 Apple 上游共享调度器设置冷却时间；冷却期间不启动新请求，已有请求可结束。若无有效值，则指数退避 + 随机抖动，基础 2 秒、单次本地退避上限 120 秒；服务端要求的更长等待不得被截断提前请求。超过任务剩余预算则标记 `RATE_LIMITED`，保留其他地区结果。
- 5xx、连接失败或超时仅对允许的瞬时错误有限重试；403、明确应用不可用、永久策略拒绝不自动重试。任务超时停止调度、取消在途请求并释放许可；未完成地区标记 `NETWORK_ERROR`，原因 `TASK_DEADLINE_EXCEEDED`（已知限流则保留 `RATE_LIMITED`）。
- 取消排队任务立即释放队列及地区容量；取消运行任务停止新增请求，安全取消在途请求及退避等待，保留终态结果。共享在途请求仅在无其他订阅任务时取消。
- 对同一 `(app_id, country_code, language_policy, parser_version)` 使用 single-flight 合并同时发生的请求；目标货币不同不重复抓取。强制刷新跳过已完成缓存，但可复用正在执行的实际刷新；不突破限速。
- MVP 部署固定单个任务执行进程（禁止通过多个 Uvicorn worker 或独立 CLI 进程绕开共享限制）；服务运行时 CLI 通过 API 提交。多实例扩展必须先实现共享队列、分布式信号量/限速、租约及故障恢复。
- 暴露运行任务数、排队任务数、Apple 在途数、请求启动速率、重试次数、冷却剩余时间、缓存命中率等指标；管理员可查看，不向普通用户暴露敏感调试信息。

### 5.10 FR-18 可用性缓存及结果汇总（P0）

- 确认 `UNAVAILABLE` 的结果采用独立负缓存，默认 6 小时，可配置；缓存键同地区价格缓存，保留原判定时间及证据，过期后允许重新验证，避免永久屏蔽已重新上架的应用。正常列表、明确无内购使用默认 1 小时缓存。
- `AVAILABILITY_UNKNOWN`、403、429、5xx、超时与解析失败不得写入未上架负缓存；默认不复用此类失败作为有效查询结果（上游冷却是独立机制）。商品未展示随公开列表快照缓存，不形成永久商品黑名单。
- 强制刷新可重新检查负缓存；普通“重试失败地区”排除已确认不可用、明确无内购与商品未展示地区。提供单独的“重新检查不可用地区”操作，按新任务执行并受同一队列与限速约束。
- 所有请求地区均需返回一条地区执行记录；单商品比较及价格矩阵保留不可用地区，即使没有商品快照。仅 `VALID` 价格进入统计、折算价图表及排名；无有效价格时返回空排名、null 汇总金额，并显示明确空状态。全部地区不可用时仍保留 App ID、请求范围及来源链接；无需虚构应用名称。

## 6. 前端产品设计

### 6.1 设计目标与视觉规范

采用桌面优先、移动端可用的数据工具风格，避免过度装饰。核心流程为“输入应用 → 选择地区 → 查询进度 → 选择商品 → 比价”。前端默认简体中文，商品名保留页面原文；支持地区中文名、英文名和代码查询。预留国际化资源及深色模式（P1）。

| 项目 | 规范 |
| --- | --- |
| 主色 | 蓝色 `#2563EB`，用于主操作及选择状态 |
| 成功/最低价 | 绿色 `#15803D`，同时使用文本标识，不能只依赖颜色 |
| 警告/数据不完整 | 琥珀色 `#B45309` |
| 失败 | 红色 `#B91C1C` |
| 页面背景 | `#F8FAFC`，卡片背景白色，深色模式另行适配 |
| 正文 | 14–16px，系统字体及中文字体回退 |
| 金额 | 等宽数字、右对齐，重要数字 24–32px |
| 间距 | 4/8px 基础网格，卡片边距 16–24px |
| 断点 | 手机 <768px；平板 768–1023px；桌面 ≥1024px |
| 可访问性 | 键盘导航、可见焦点、表单标签、状态文本、足够对比度 |

### 6.2 信息架构与路由

```text
App Store Price Tracker
├── 价格查询 /                         P0
├── 查询任务 /tasks                    P0
│   └── 任务详情 /tasks/:taskId          P0
├── 比价结果 /tasks/:taskId/results       P0
├── 历史价格 /apps/:appId/history         P1
├── 商品映射 /apps/:appId/mappings        P1（管理）
├── 应用收藏 /favorites                 P2
└── 系统设置 /settings                  P1（管理）
```

桌面采用顶部导航 + 主内容区（最大宽度建议 1440px）。可在页面较复杂时增加局部侧栏；手机端顶部导航折叠，结果表格支持横向滚动或切换为地区卡片。管理页面在开放多用户之前应仅向受信任部署环境或已鉴权管理员开放。

### 6.3 首页 / 查询页（P0）

```text
┌────────────────────────────────────────────────────────────┐
│ App Store Price Tracker      价格查询 | 查询任务 | 历史     │
├────────────────────────────────────────────────────────────┤
│                  全球 App Store 内购价格查询                │
│       比较不同地区公开内购标价，统一折算为指定货币           │
│                                                            │
│ App Store URL / App ID                                     │
│ [ https://apps.apple.com/tr/app/.../id6475594930          ] │
│ 地区范围 [常用地区 v] [选择地区 (6)]   目标货币 [CNY v]       │
│ [ ] 强制刷新（跳过价格缓存，仍受限速）                       │
│                                         [ 开始查询 ]       │
├────────────────────────────────────────────────────────────┤
│ 最近查询（如有）                                           │
│ 应用名称          地区数         状态          时间    查看 │
└────────────────────────────────────────────────────────────┘
```

| 控件 | 交互要求 |
| --- | --- |
| 应用输入框 | 支持粘贴 URL 或 ID、清空、回车提交；错误时提示合法格式 |
| 地区范围 | 原链接地区、常用地区、自定义地区、全部已启用地区 |
| 地区选择器 | 搜索中文/英文/代码，按洲或地区组分组，支持全选、清空、显示已选数量 |
| 目标货币 | 默认 CNY；支持搜索 ISO 代码及名称，仅展示当前支持的目标货币 |
| 强制刷新 | 默认关闭；提示缓存可能缩短查询时间 |
| 开始查询 | 校验 App ID、至少一个地区、目标货币；提交期间防止重复点击 |
| 最近查询 | 展示最近任务的应用、状态、采集时间，点击进入已有结果 |

首次访问建议默认选择常用地区（例如 CN、HK、US、JP、TR、IN，实际以启用清单为准）。高级选项可折叠，避免把并发等全局运维参数暴露给普通用户。全部地区模式应提示可能耗时较长，不承诺具体完成时间。

### 6.4 任务进度页（P0）

```text
┌────────────────────────────────────────────────────────────┐
│ 应用名称 / App ID                       [取消剩余任务]     │
│ 正在抓取地区价格                                          │
│ [████████████░░░░░░]  12 / 20 个地区已完成                 │
│ 成功 10     无内购 1     失败 1     待处理 8               │
├────────────────────────────────────────────────────────────┤
│ 地区              状态          内购数          采集时间    │
│ 美国 US           成功            4             ...        │
│ 日本 JP           抓取中          —             —          │
│ 土耳其 TR         限流            —             ...        │
│ ...                                                        │
│ [仅看失败] [重试失败地区]             [查看已有结果]        │
└────────────────────────────────────────────────────────────┘
```

- 页面根据 task_id 恢复任务，不因浏览器刷新丢失任务。
- 运行中默认每 2 秒轮询一次；非活动页面可放慢频率，错误时退避，进入终态后停止轮询。
- 同时展示抓取地区计数、处理阶段、成功/失败/无内购/不可用等分类。新增排队位置（可得时）、等待调度、退避等待及上游冷却提示；不承诺准确完成时间。
- `UNAVAILABLE` 显示灰色“应用未上架/不可用”，属于已完成而非失败，不提供普通重试按钮；`AVAILABILITY_UNKNOWN` 显示“可用性待确认”，可手动重新检查。任务队列已满显示“当前查询任务较多，请稍后重试”，保留用户输入，按 Retry-After 控制提交按钮。
- 进度分类互斥：成功、部分解析、明确无内购、未展示、应用不可用、可用性未知、失败、取消；等待/抓取/退避均属于未完成。所有不可用地区正常计入已完成数量。
- 支持查看已有结果，未完成结果标记为临时视图；没有汇率时显示本地价格而不是虚假折算结果。
- 取消、重试操作应确认适用状态；重试只针对可重试异常，返回新任务并保持原任务可查。
- 失败时展示可读原因和下一步操作，不直接把堆栈或敏感请求头暴露给前端。

### 6.5 比价结果页（P0，核心页面）

```text
┌──────────────────────────────────────────────────────────────────┐
│ [图标] Juno: New Origins                     [刷新价格] [导出 v]  │
│ App ID: 6475594930 | 公开内购标价 | 采集时间范围: ...              │
│ 地区覆盖: 有效比价 18 / 请求 20    [查看异常地区]                  │
├──────────────────────────────────────────────────────────────────┤
│ 商品 [Remove Ads v]    目标货币 [CNY v]    基准地区 [CN v]          │
│ [单商品比价] [地区矩阵] [未匹配商品]                               │
├────────────────────┬────────────────────┬────────────────────────┤
│ 最低折算价格         │ 最高折算价格         │ 相较基准地区            │
│ ¥ X.XX / 地区       │ ¥ Y.YY / 地区       │ 节省 XX% / 不可比较      │
├────────────────────┴────────────────────┴────────────────────────┤
│ 地区价格分布：横向柱状图（由低到高，显示可用结果）                  │
│ US  ███████             ¥ X.XX                                    │
│ JP  █████████           ¥ Y.YY                                    │
├──────────────────────────────────────────────────────────────────┤
│ [搜索地区] [货币 v] [匹配状态 v] [仅有效价格]   [价格升序 v]       │
│ 地区     本地价格    货币    折算 CNY    较最低价    匹配    来源 │
│ ...                                                               │
│ 汇率来源及日期 | 数据范围说明 | 标价不等于实际支付成本             │
└──────────────────────────────────────────────────────────────────┘
```

**应用头部：** 展示图标、应用名、App ID、开发者（若可用）、原始页面链接、实际采集时间范围、缓存命中说明及数据完整性提示。刷新创建新任务；导出使用当前结果快照和筛选条件，明确导出范围。

**商品选择：** 下拉或可搜索列表展示标准商品名、可比较地区数、匹配方式。默认选择第一个有有效跨区结果的商品；不可比较商品仍可查看原始地区记录。切换商品不重新抓取。

**价格概览：** 展示当前商品的最低、最高折算价格及其地区、价差、与基准地区比较结果。缺少基准、只有一个有效地区或分母为零时显示“不可比较”或恰当说明。并列最低价可列出多个地区。

**图表：** ECharts 横向柱状图默认展示价格最低的前 15–20 个有效地区，注明展示数量；支持切换全部有效地区。悬浮提示显示原价、折算价、货币、实际汇率日期。图表排序与明细表保持语义一致，缺失价格不绘制为零。

**价格明细表：**

| 列 | 要求 |
| --- | --- |
| 国家/地区 | 中文名、地区代码 |
| 商品名称 | 当地原始名称；可展开查看标准名与匹配依据 |
| 本地价格 | 原始价格文本 |
| 货币 | ISO 4217 代码 |
| 折算价格 | 目标货币金额；支持数值排序 |
| 较最低价 | 涨幅百分比，缺失时显示 `—` |
| 较基准地区 | 金额差或节省百分比，缺失时显示 `—` |
| 匹配状态 | ID、名称、人工确认或未匹配 |
| 数据状态 | 正常、应用不可用、商品确认不可售、商品未展示、无内购、待确认、解析异常、缺汇率等；缓存独立标识 |
| 采集时间 | 原始价格实际采集时间 |
| 来源 | 打开该地区 Apple 官方页面（新标签页） |

桌面表格支持固定地区列、排序、搜索、分页（默认 20 条）和复制金额；移动端可隐藏次要列并通过展开行查看。默认最低价依据整个当前查询商品的有效地区集合计算，不因分页或展示过滤改变；若提供“按筛选范围重算”，需明确切换计算口径。

**不可用及缺失结果交互：** 默认有效价格按价格升序，其他地区按状态、地区代码排序置于末尾，不静默删除。提供“仅有效价格”“应用不可用”“商品未展示”“查询异常”筛选；概览分别统计不可用、未展示、异常及可比地区。中国大陆若确认不可用，显示 `— 应用未上架/不可用`，点击详情展示检查时间、原始链接与判定原因。若基准地区不可用，显示“基准地区不可用，无法计算差价”，不得自动换为其他地区。全部地区不可用时保留地区清单，显示“所选地区均未发现可用应用（已确认不可用）”；其他无有效价格情形显示具体原因，隐藏空图表及最低价卡片。允许重新选择地区、重新检查不可用地区或返回查询页。

### 6.6 地区 × 商品价格矩阵（P0）

用于同时比较多个商品，便于观察某地区是否普遍低价。

```text
                 商品 A        商品 B        商品 C
美国 US          ¥ 7.00        ¥ 20.00       — 未展示
日本 JP          ¥ 8.00        ¥ 22.00       ¥ 5.00
土耳其 TR        ¥ 6.00        — 缺汇率      ¥ 4.00
中国大陆 CN      — 应用不可用   — 应用不可用   — 应用不可用
```

以上为布局示意。行是地区、列是已匹配标准商品，默认单元格显示折算价格，允许切换本地价格。每列独立标记最低价；禁止对不同商品的价格直接排名。固定首列与表头，支持横向滚动、商品列选择、地区筛选、单元格详情及导出。应用不可用、商品确认不可售、商品未展示、未匹配、解析失败和缺汇率必须有可区分的单元格状态；不可用地区可整行提示，但导出仍保留各商品状态。不得将部分商品价格相加后直接宣称某地区整体最便宜。

### 6.7 未匹配与异常数据视图（P0/P1）

P0：显示原始商品名、地区、价格、无法匹配原因、候选标准商品（若存在）；提供独立异常地区列表及重试入口。P1：管理员可建立、修正或撤销商品映射，预览受影响地区，并记录修改时间、映射版本及操作者（如有）。同一地区出现一对多冲突时需拒绝保存或要求解决冲突。

### 6.8 历史查询与趋势页（P1）

- 按 App ID、标准商品、地区及日期范围筛选。
- 提供本地标价趋势、历史汇率折算趋势、按当前汇率折算的对照模式。
- 图表不对缺失数据自动填零；多货币本地价格避免使用单一不加说明的数轴，可按地区拆分。
- 显示历史最低价及对应日期、采样频率、实际数据点。只对已采集数据作结论。
- 支持历史任务结果回溯及 JSON/CSV/Excel 导出。

### 6.9 系统设置（P1）

包含默认目标货币、默认地区组、展示小数位、缓存偏好、已启用地区、抓取参数、汇率 Provider 及服务健康状态。前端不得直接存储或展示服务端 API 密钥；全局参数通过受保护的管理接口修改。P0 可通过配置文件与环境变量完成同等运维配置。

### 6.10 前端组件及目录建议

```text
frontend/
├── nuxt.config.ts
├── package.json
├── pnpm-lock.yaml
├── pages/
│   ├── index.vue
│   ├── tasks/
│   │   ├── index.vue
│   │   └── [taskId]/
│   │       ├── index.vue
│   │       └── results.vue
│   └── apps/[appId]/
│       ├── history.vue
│       └── mappings.vue
├── components/
│   ├── AppSearchForm.vue
│   ├── StorefrontSelector.vue
│   ├── CurrencySelector.vue
│   ├── AppSummary.vue
│   ├── TaskProgress.vue
│   ├── RegionStatusTable.vue
│   ├── ProductSelector.vue
│   ├── PriceSummary.vue
│   ├── PriceBarChart.vue
│   ├── PriceComparisonTable.vue
│   ├── PriceMatrix.vue
│   ├── UnmatchedProducts.vue
│   └── ExchangeRateInfo.vue
├── composables/
│   ├── useApi.ts
│   ├── useTaskPolling.ts
│   └── useComparison.ts
├── stores/
│   ├── preferences.ts
│   └── tasks.ts
├── types/
│   └── api.ts
└── tests/
```

前端状态划分：查询参数和 UI 偏好可保存在 URL query 或本地存储（不含敏感信息）；后端任务 ID 和结果快照 ID 为业务事实来源；避免在前端使用 JavaScript Number 重算权威金额、排名及差价，必要时使用十进制库。加载态采用骨架屏，空态、局部失败、全部失败及缓存过期各有独立提示。

## 7. REST API 设计

### 7.1 通用约定

- API 前缀 `/api/v1`；JSON UTF-8；OpenAPI 自动生成接口文档。
- 时间使用 ISO 8601 UTC 格式，前端根据用户时区展示。
- App ID、商品 ID、任务 ID、金额及汇率均使用字符串序列化；计数、分页参数使用整数。
- `null` 表示缺失或不可计算，不能使用 `0` 代替。
- 分页默认 20 条，最大 200 条；排序字段采用白名单；非法地区、货币或参数返回明确错误。
- 对任务提交执行幂等控制及资源上限检查；相同幂等键不能产生多个不同任务。

### 7.2 接口清单

| 方法 | 路径 | 说明 | 优先级 |
| --- | --- | --- | --- |
| GET | `/api/v1/storefronts` | 已配置地区及启用状态 | P0 |
| GET | `/api/v1/currencies` | 支持的目标货币 | P0 |
| POST | `/api/v1/tasks` | 创建采集任务 | P0 |
| GET | `/api/v1/tasks` | 查询任务列表 | P0 |
| GET | `/api/v1/tasks/{task_id}` | 查询任务详情、阶段与进度 | P0 |
| GET | `/api/v1/tasks/{task_id}/regions` | 地区状态及采集明细 | P0 |
| POST | `/api/v1/tasks/{task_id}/cancel` | 取消剩余任务 | P0 |
| POST | `/api/v1/tasks/{task_id}/retry` | 重试失败地区，创建新任务 | P0 |
| GET | `/api/v1/tasks/{task_id}/products` | 任务中的商品分组 | P0 |
| GET | `/api/v1/tasks/{task_id}/comparison` | 单商品比价与统计 | P0 |
| GET | `/api/v1/tasks/{task_id}/matrix` | 地区与商品价格矩阵 | P0 |
| GET | `/api/v1/tasks/{task_id}/unmatched` | 未匹配商品 | P0 |
| POST | `/api/v1/tasks/{task_id}/conversions` | 基于已有价格建立新的目标货币换算结果 | P0 |
| GET | `/api/v1/tasks/{task_id}/export` | 导出 JSON/CSV，P1 支持 XLSX | P0/P1 |
| GET | `/api/v1/apps/{app_id}` | 应用信息 | P0 |
| GET | `/api/v1/apps/{app_id}/history` | 历史价格快照查询 | P1 |
| GET | `/api/v1/apps/{app_id}/mappings` | 商品映射列表 | P1 |
| PUT | `/api/v1/apps/{app_id}/mappings` | 更新商品映射（管理） | P1 |
| GET | `/api/v1/exchange-rates` | 查询缓存汇率及日期 | P0 |
| GET | `/healthz` | 存活检查 | P0 |
| GET | `/readyz` | 就绪检查 | P0 |

### 7.3 创建任务

```http
POST /api/v1/tasks
Content-Type: application/json
```

```json
{
  "app": "https://apps.apple.com/tr/app/juno-new-origins/id6475594930",
  "region_mode": "selected",
  "regions": ["us", "tr", "jp", "cn"],
  "target_currency": "CNY",
  "force_refresh": false
}
```

`region_mode` 支持 `selected` 和 `all`，前者要求地区列表非空；后者不接受非空地区列表。任务创建时将启用地区集合固化，避免配置变更改变已提交任务的范围。响应 `202 Accepted`：

```json
{
  "task_id": "task_001",
  "app_id": "6475594930",
  "status": "QUEUED",
  "total_regions": 4,
  "target_currency": "CNY"
}
```

队列已满或全局待处理地区配额不足时返回 `429 Too Many Requests`、`Retry-After` 响应头和错误码 `QUEUE_FULL` 或 `REGION_CAPACITY_EXCEEDED`；不返回虚假 task_id。单任务地区数超限返回 422 / `REGION_LIMIT_EXCEEDED`。队列不可用返回 503。重复幂等提交优先返回已存在任务，不再次消耗容量。

### 7.4 查询任务进度

```http
GET /api/v1/tasks/task_001
```

```json
{
  "task_id": "task_001",
  "app_id": "6475594930",
  "status": "RUNNING",
  "stage": "FETCHING",
  "progress": {
    "total": 4,
    "completed": 2,
    "success": 1,
    "failed": 0,
    "no_iap": 0,
    "unavailable": 1,
    "availability_unknown": 0,
    "not_listed": 0,
    "partial_parse": 0,
    "cancelled": 0,
    "pending": 1,
    "fetching": 1,
    "retry_wait": 0,
    "percent": 50
  },
  "result_available": true,
  "created_at": "2026-11-24T00:00:00Z"
}
```

进度对象各终态地区分类计数必须互斥并与 `completed` 对账；`pending + fetching + retry_wait + completed = total`。任务级可附加 `queue_position`（未知时 null）、`retry_after_seconds`（冷却时）、`result_status`（如 `NO_COMPARABLE_PRICES`）。地区详情接口返回 `availability_reason`、`evidence_type`、`retryable`、`http_status`、`source_url`、`final_url`、`checked_at`、`cache_hit` 及下次重试时间（若有）。`UNAVAILABLE` 不计入 `failed`。

示例：CN 有明确不可用证据时，地区详情返回 `status: UNAVAILABLE`、`retryable: false`、`availability_reason: APP_NOT_AVAILABLE_IN_STOREFRONT`，没有价格快照；该示例为模拟结果而非当前上架结论。

### 7.5 获取比价结果

```http
GET /api/v1/tasks/task_001/comparison?product_id=product_001&sort=converted_price&order=asc&baseline_region=cn&page=1&page_size=20
```

以下为虚构数据的接口示例：

```json
{
  "task_id": "task_001",
  "result_version": "result_001",
  "product": {
    "id": "product_001",
    "name": "Example Purchase",
    "match_status": "NAME_MATCH"
  },
  "target_currency": "CNY",
  "scope": {
    "requested_regions": 4,
    "comparable_regions": 2,
    "failed_regions": 1,
    "app_unavailable_regions": 1,
    "product_not_listed_regions": 0
  },
  "exchange": {
    "provider": "frankfurter",
    "batch_id": "fx_001",
    "stale": false,
    "mixed_rate_dates": false
  },
  "summary": {
    "min_price": "7.00",
    "min_regions": ["us"],
    "max_price": "8.00",
    "max_regions": ["jp"],
    "spread": "1.00",
    "baseline_region": "cn",
    "baseline_price": null
  },
  "items": [
    {
      "country_code": "us",
      "local_name": "Example Purchase",
      "raw_price": "$1.00",
      "amount": "1.00",
      "currency": "USD",
      "converted_price": "7.00",
      "fx_rate": "0.142857142857142857",
      "fx_rate_direction": "TARGET_TO_LOCAL",
      "fx_date": "2026-11-23",
      "above_min_percent": "0.00",
      "saving_vs_baseline_percent": null,
      "match_method": "NORMALIZED_NAME",
      "price_status": "VALID",
      "source_url": "https://apps.apple.com/us/app/id6475594930",
      "collected_at": "2026-11-24T00:00:05Z"
    }
  ],
  "pagination": {"page": 1, "page_size": 20, "total": 4}
}
```

示例 `items` 仅展示一条有效记录，正式返回应包含分页范围内的全部请求地区（默认包含不可比地区，可筛选），缺失价格由后端结合地区记录派生，不制造价格快照。模拟 CN 行如下：

```json
{
  "country_code": "cn",
  "region_status": "UNAVAILABLE",
  "price_status": "APP_UNAVAILABLE",
  "local_name": null,
  "raw_price": null,
  "amount": null,
  "currency": null,
  "converted_price": null,
  "fx_rate": null,
  "above_min_percent": null,
  "saving_vs_baseline_percent": null,
  "source_url": "https://apps.apple.com/cn/app/id6475594930",
  "retryable": false
}
```

`scope` 分类按当前商品互斥汇总，包含有效、应用不可用、无内购、商品不可售、商品未展示、待确认、未匹配、缺汇率、价格解析异常、抓取失败及未完成/取消地区；零值分类可省略，但总数必须对账。无可比地区时 `summary.min_price`、`max_price`、`spread` 等为 null，`min_regions` 为 []，接口仍返回 200。转换接口接收目标货币及汇率刷新偏好，返回独立的 `result_version`；后续比价、矩阵和导出接口可通过该版本读取一致的换算结果。

### 7.6 错误响应与 HTTP 状态码

```json
{
  "error": {
    "code": "INVALID_APP_URL",
    "message": "请输入合法的 App Store URL 或数字 App ID",
    "request_id": "req_001",
    "retryable": false
  }
}
```

| HTTP 状态 | 适用情况 |
| --- | --- |
| 200 | 查询或操作成功 |
| 202 | 异步任务已接受 |
| 400 / 422 | 请求参数无效 |
| 401 / 403 | 未认证或没有管理权限（启用鉴权时） |
| 404 | 请求的应用、任务或结果版本不存在 |
| 409 | 状态冲突或幂等键冲突 |
| 429 | 本服务的任务提交或查询限流 |
| 503 | 队列不可用或系统无法接受新任务 |

上游某地区失败不应直接导致整个任务查询 API 返回 500，应通过地区结果及任务状态表达。

## 8. 数据库设计

### 8.1 核心实体关系

```mermaid
erDiagram
    APPS ||--o{ CRAWL_TASKS : queried_by
    APPS ||--o{ IAP_PRODUCTS : contains
    CRAWL_TASKS ||--o{ CRAWL_RESULTS : includes
    STOREFRONTS ||--o{ CRAWL_RESULTS : requested_for
    CRAWL_RESULTS ||--o{ PRICE_SNAPSHOTS : observes
    IAP_PRODUCTS o|--o{ PRICE_SNAPSHOTS : matched_to
    IAP_PRODUCTS ||--o{ PRODUCT_ALIASES : has
    CRAWL_TASKS ||--o{ COMPARISON_VERSIONS : produces
    FX_BATCHES ||--o{ EXCHANGE_RATES : contains
    FX_BATCHES o|--o{ COMPARISON_VERSIONS : used_by
    COMPARISON_VERSIONS ||--o{ COMPARISON_ITEMS : contains
    PRICE_SNAPSHOTS ||--o{ COMPARISON_ITEMS : derived_from
```

### 8.2 数据表

| 表名 | 关键字段 | 说明 |
| --- | --- | --- |
| `apps` | `app_id` PK, `name`, `bundle_id`, `developer`, `icon_url`, `updated_at` | 应用元数据 |
| `storefronts` | `country_code` PK, `name_zh`, `name_en`, `default_currency`, `locale`, `enabled`, `verified_at` | 地区配置 |
| `crawl_tasks` | `id` PK, `app_id` FK, `parent_task_id`, `requested_regions`, `target_currency`, `status`, `stage`, `created_at`, `finished_at` | 查询任务 |
| `crawl_results` | `id` PK, `task_id` FK, `country_code` FK, `status`, `source_url`, `error_code`, `attempts`, `fetched_at`, `cache_source_id`, `http_status`, `final_url`, `availability_reason`, `evidence_type`, `retryable`, `next_retry_at` | 地区执行记录 |
| `iap_products` | `id` PK, `app_id` FK, `apple_product_id`, `canonical_name`, `product_type`, `subscription_period` | 标准商品 |
| `product_aliases` | `id` PK, `product_id` FK, `country_code`, `language`, `alias`, `mapping_version` | 经确认的别名 |
| `price_snapshots` | `id` PK, `crawl_result_id` FK, `product_id` nullable FK, `apple_product_id`, `local_name`, `raw_price`, `amount`, `currency`, `match_status`, `parse_status`, `parser_version`, `collected_at` | 原始价格快照 |
| `fx_batches` | `id` PK, `provider`, `base_currency`, `fetched_at`, `stale` | 汇率批次 |
| `exchange_rates` | `id` PK, `batch_id` FK, `quote_currency`, `rate`, `rate_date` | 汇率明细 |
| `comparison_versions` | `id` PK, `task_id` FK, `fx_batch_id` nullable FK, `mapping_version`, `target_currency`, `created_at`, `provisional` | 固定比价版本 |
| `comparison_items` | `id` PK, `version_id` FK, `snapshot_id` FK, `product_id` nullable FK, `converted_price`, `match_method`, `fx_status` | 比价衍生结果 |

### 8.3 约束及持久化策略

- `crawl_results` 对 `(task_id, country_code)` 建立唯一约束；尝试过程可另外记录日志，不覆盖已完成的历史采集事实。所有地区（包括不可用）均记录终态；无价地区不插入 `price_snapshots`。负缓存通过已确认不可用的地区记录及过期时间索引查询，保存证据类型与来源；商品缺失行按固定结果版本的地区记录及匹配快照派生，避免后续映射变动污染历史结果。
- `crawl_tasks` 增加 `started_at`、`deadline_at`、`result_status`，地区记录可增加 `cache_expires_at`；任务容量校验、接收和入队必须原子协调。
- `iap_products` 在有稳定商品 ID 时对 `(app_id, apple_product_id)` 建立条件唯一约束。
- `exchange_rates` 对 `(batch_id, quote_currency)` 建立唯一约束。
- 为应用、商品、地区、时间及任务状态建立查询索引；SQLite 启用外键约束、WAL 与合理的 busy timeout，限制长写事务。
- 使用 UTC 时间与数据库迁移；导出、排序和计算不得依赖 SQLite 文本金额的字典序。
- 缓存命中可以通过 `cache_source_id` 引用旧采集记录及快照，不制造新的历史价格变化点。
- 原始名称、金额、来源及采集时间不可覆盖；新映射、新汇率或重新解析产生新版本。若原始快照含首次匹配信息，应视为当时的匹配结果，而非全局当前事实。
- 原始 HTML 默认不长期保存；调试保留时设置体积、保留期限和清理规则。
- 数据备份应使用 SQLite 一致性备份机制或 PostgreSQL 标准备份方式，定期验证恢复。

## 9. CLI 与数据导出

CLI 复用后端核心服务，不独立维护另一套爬虫及比价逻辑。独立运行模式与 API 客户端模式至少实现一种，禁止两个模式无协调地同时写入同一 SQLite 文件。

```bash
# 指定地区
appstore-price scan 6475594930 --regions us,tr,jp,cn --currency CNY

# 扫描全部已启用地区
appstore-price scan 6475594930 --all-regions --currency CNY

# 筛选指定商品并导出
appstore-price scan 6475594930 --regions us,tr,jp \
  --product "Example Purchase" --sort price --output prices.csv

# 结构化输出
appstore-price scan 6475594930 --regions us,tr,jp --format json
```

- JSON 模式标准输出仅包含 JSON，进度及日志输出到 stderr。
- 建议退出码：`0` 成功（包括全部地区确认不可用，另输出无有效价格提示）、`1` 运行失败、`2` 参数错误、`3` 部分成功、`4` 服务任务容量不足。
- CSV 使用 UTF-8（可选 BOM 便于 Excel 打开），对以 `= + - @` 等起始的外部文本执行表格公式注入防护；数值列保持正确的数值语义。
- 导出至少包含 App ID、商品名、地区、原始价格、货币、折算价格、汇率、汇率日期、采集时间、匹配状态、地区状态、商品价格状态、不可用原因和来源。缺失金额输出 JSON null / CSV 空字段；默认包含不可用地区，无商品时仍可导出地区执行清单。
- XLSX（P1）建议分为“比价结果”“地区矩阵”“未匹配商品”“采集异常”“汇率信息”五个工作表。

## 10. 非功能性需求

| 编号 | 类别 | 要求与验收口径 |
| --- | --- | --- |
| NFR-01 | 性能 | 全局 5、单任务 3 个在途 Apple 请求；全局 2 请求/秒、最多 3 个运行任务、30 个排队任务；所有限制可配置并可验证 |
| NFR-02 | 响应 | 本地测试环境、不包含上游访问的常规任务提交与进度接口，P95 目标 ≤500ms；采用 5 个并发客户端、至少 100 次请求进行测试 |
| NFR-03 | 可用性 | 单地区失败不得中断其他地区；上游超时和汇率失败均有可读状态 |
| NFR-04 | 数据准确性 | 已验证的金额测试样例解析准确；所有缺失、歧义及失败数据不进入排名 |
| NFR-05 | 安全 | 严格 URL 允许列表、重定向校验、请求超时与响应体限制；防止 SSRF、XSS、公式注入和资源滥用 |
| NFR-06 | 可维护性 | 抓取、解析、汇率、匹配、存储、展示分层；核心模块具备自动化测试 |
| NFR-07 | 可观测性 | 日志包含任务 ID、App ID、地区、耗时、HTTP 状态、重试次数及解析器版本；不输出凭证 |
| NFR-08 | 部署 | 可通过 Docker Compose 启动，容器重建后数据库及必要配置不丢失 |
| NFR-09 | 可访问性 | 核心查询流程支持键盘操作；手机端 375px 宽度下无整页异常横向溢出，矩阵可局部滚动 |
| NFR-10 | 数据可追溯 | 每个有效价格可追溯来源 URL、采集时间及使用的汇率批次 |
| NFR-11 | 安全运维 | 默认仅绑定受信任网络；公网部署必须配置 TLS、认证、任务配额和管理权限 |
| NFR-12 | 兼容性 | 支持当前主流 Chromium、Firefox、Safari；具体版本在发布测试清单中固定 |

上游请求速度、页面可用性和覆盖率受 Apple 及汇率服务影响，不设未经验证的全地区固定完成时间承诺。必须对请求队列容量、任务数、导出规模、数据库连接数及磁盘空间设置可配置上限。

## 11. 工程目录及部署设计

```text
appstore-price-tracker/
├── README.md
├── compose.yaml
├── .env.example
├── config/
│   ├── storefronts.yaml
│   ├── settings.yaml
│   └── product_aliases.yaml
├── backend/
│   ├── pyproject.toml
│   ├── uv.lock
│   ├── Dockerfile
│   ├── alembic.ini
│   ├── migrations/
│   ├── src/appstore_tracker/
│   │   ├── api/
│   │   ├── cli.py
│   │   ├── config.py
│   │   ├── models.py
│   │   ├── crawler/
│   │   ├── parser/
│   │   ├── exchange/
│   │   ├── service/
│   │   └── storage/
│   └── tests/
│       ├── fixtures/
│       ├── test_parser.py
│       ├── test_price.py
│       ├── test_matcher.py
│       ├── test_exchange.py
│       └── test_api.py
├── frontend/
│   ├── Dockerfile
│   ├── nuxt.config.ts
│   ├── package.json
│   ├── pnpm-lock.yaml
│   └── ...
└── deploy/
    └── nginx.conf
```

### 11.1 Docker Compose 逻辑设计

```yaml
# 部署设计示例；依赖对应 Dockerfile、Nginx 配置和应用实现。
services:
  backend:
    build: ./backend
    restart: unless-stopped
    environment:
      APP_CONFIG: /app/config/settings.yaml
      DATABASE_URL: sqlite:////app/data/appstore.db
    volumes:
      - ./config:/app/config:ro
      - appstore_data:/app/data
    expose:
      - '8000'
  frontend:
    build: ./frontend
    restart: unless-stopped
    depends_on:
      - backend
    ports:
      - '127.0.0.1:8080:80'
volumes:
  appstore_data:
```

前端构建静态 SPA，由 Nginx 托管，`/api/` 代理至 `backend:8000` 并支持前端路由回退。前后端同源访问，不将后端数据库或管理端口直接暴露至外网。正式部署补充健康检查、非 root 运行、镜像版本固定、日志轮转和资源限制。若后续采用 SSR，应相应调整 Nuxt 容器与反向代理方式。

### 11.2 配置与环境

- 配置加载优先级：环境变量覆盖 YAML，YAML 覆盖程序默认值。
- 必要配置项：地区清单、默认目标货币、允许的 Apple 主机、抓取限速、重试、缓存、数据库及汇率 Provider。
- 敏感 API Key 通过环境变量或 Secret 管理，不提交至 Git 仓库。
- 启动时校验配置及执行数据库迁移；无法读取关键配置时明确报错，不静默降级。
- 后端需要访问允许的 Apple 页面及汇率 API；无公网访问的环境只能使用合法配置的出站访问、离线缓存或导入的数据，不保证实时抓取。

## 12. 测试与验收标准

### 12.1 技术可行性验证（开发前置）

使用用户提供的 App ID `6475594930` 及 US、TR、JP、CN 等候选地区（包括可能不可用的地区）作为首批验证对象，同时选择其他具有不同语言、订阅及价格格式的应用。保存允许使用的最小 HTML 测试片段或合成 fixture。

| 编号 | 验证项 | 通过条件 |
| --- | --- | --- |
| POC-01 | HTTP 获取内购列表 | 目标地区在正常允许访问时，HTTP 响应中可提取内购数据，或明确说明需回退及其限制 |
| POC-02 | 结构化 JSON | 确定实际数据路径及字段；无法获取则形成 DOM 解析方案 |
| POC-03 | 商品 ID | 验证是否存在跨地区稳定 ID；不存在则落实名称匹配及人工确认策略 |
| POC-04 | 语言与地区 | 验证 `?l=en`、重定向和页面实际 locale；不假定其必然生效 |
| POC-05 | 货币清单 | 验证首批地区的实际货币，检查目标汇率 Provider 覆盖及缺失策略 |
| POC-06 | 访问合规 | 核对网站访问条款和 robots.txt；不采用不被允许的自动化路径 |
| POC-07 | 地区不可用证据 | 对比可访问及疑似不可用地区的 HTTP 状态、跳转与公开页面特征；形成可重现判定规则，无充分证据时返回未知 |

POC 未通过的能力不得在发布说明中宣称已支持；若合法的公开数据采集方式整体不可行，需调整产品范围或数据源后再实施。

### 12.2 功能验收用例

| 编号 | 测试场景 | 预期结果 |
| --- | --- | --- |
| AC-01 | 输入完整 App Store URL 或数字 App ID | 识别同一应用，可构造指定地区的请求 |
| AC-02 | 输入非 Apple 域名、恶意 URL 或非法 App ID | 参数被拒绝，不发起任意外部请求 |
| AC-03 | 选择多个有效地区或全部启用地区 | 任务记录准确固化地区范围，并返回 task_id |
| AC-04 | 合法 HTML/JSON 样例 | 提取预期商品名称、价格、货币及来源 |
| AC-05 | 土耳其、印尼、韩国等数字格式样例 | `49,99`、`15.000`、`6,600` 正确转换为相应十进制金额 |
| AC-06 | 歧义货币、无法解析价格 | 保留原始文本，不进入排名，不填零 |
| AC-07 | 目标 CNY、报价 JPY、示例 rate=20、当地金额=200 | 结果为 10 CNY；同币种不请求汇率 |
| AC-08 | 某币种没有可用汇率 | 本地价格正常展示，折算价为 null，提示缺汇率 |
| AC-09 | 商品 ID 相同、名称不同 | 在 ID 已验证稳定时正确归并 |
| AC-10 | 同名冲突、翻译未确认或不同订阅周期 | 不错误合并，显示未匹配或待确认 |
| AC-11 | 一地区超时、其他地区成功 | 返回部分成功，有效地区仍可比价 |
| AC-12 | 429、403、404 或跨地区重定向 | 分别按限流、访问拒绝、实际不可用证据或地区不匹配策略处理 |
| AC-13 | 页面结构发生变化 | 返回解析失败或未展示状态，不假装没有内购 |
| AC-14 | 查询有效价格含并列最低价、零基准或缺失值 | 正确排序与并列标记，非法百分比不计算 |
| AC-15 | 切换目标货币 | 不重新访问 Apple，生成独立换算版本 |
| AC-16 | 重复查询命中缓存 | 返回原采集时间，历史记录不制造新价格点 |
| AC-17 | 页面刷新、取消、重试 | 可恢复任务；取消停止新增请求；重试保留旧任务 |
| AC-18 | 地区矩阵存在未展示和缺汇率 | 每列独立排名，缺失状态可区分 |
| AC-19 | 导出 CSV/JSON | 数据与所选结果版本及范围一致，公式注入测试通过 |
| AC-20 | Docker 容器重建与后端异常退出 | 数据仍存在，旧运行任务恢复或标记中断 |
| AC-21 | 并行提交多个任务 | 全局并发及请求速率不超过配置上限 |
| AC-22 | 375px 手机、平板、桌面分辨率 | 查询、进度和比价核心流程均可完成 |
| AC-23 | 汇率过期或报价日期不一致 | 提示实际汇率日期、过期状态及不一致，不误导用户 |
| AC-24 | P1 历史趋势与人工映射修改 | 历史快照保留，重算与修改生成独立版本 |
| AC-25 | 三个任务并发扫描，每个至少 20 地区 | mock 实测全局在途 ≤5、单任务 ≤3、请求启动间隔 ≥500ms（计时容差由测试明确）；短任务不被长任务持续饿死 |
| AC-26 | 运行及等待队列达到上限，再提交任务 | 返回 429、Retry-After，无新任务记录；单任务地区超限返回 422 |
| AC-27 | Apple 返回 429 + Retry-After | 全局冷却，退避不占在途许可，重试仍计入速率，超预算终止该地区 |
| AC-28 | 请求异常、任务取消及超时 | 许可与配额全部释放，无死锁；已完成地区结果保留 |
| AC-29 | 模拟 Juno 国区确认不可用，TR/US 正常 | CN 标记 UNAVAILABLE，其他地区正常比价，CN 不计失败、不进入排名且价格为 null |
| AC-30 | CN 返回普通 404 或跨区跳转，无不可用证据 | 分别为 AVAILABILITY_UNKNOWN 或 REGION_MISMATCH，不写未上架负缓存、不使用其他地区价格 |
| AC-31 | 应用可用但某商品未列出、匹配歧义或部分解析 | 分别为 PRODUCT_NOT_LISTED、UNMATCHED 或 UNKNOWN；不推断不可购买 |
| AC-32 | 全部所选地区确认不可用 | 任务 SUCCEEDED、NO_COMPARABLE_PRICES；100% 进度，空排名及 null 汇总，前端保留地区清单 |
| AC-33 | 确认不可用的地区负缓存命中、到期、强制刷新 | 保留检查时间；命中无外部请求；到期/强制刷新重新验证，恢复上架后正常入榜 |
| AC-34 | 两任务同时请求相同应用地区，目标货币不同 | 共享在途抓取；一个任务取消不影响仍订阅的任务；各自独立换算 |
| AC-35 | 不可用地区作为基准、矩阵展示及导出 | 不计算基准差价；显示明确原因，缺失价格非零，API/CSV/前端状态一致 |
| AC-36 | 输入 URL 对应地区不可用，其他所选地区可用 | 不提前终止任务，从其他成功地区获取元数据及价格 |
| AC-37 | 负缓存期间上游返回 403/429 或网络故障 | 不将错误记录写为未上架或刷新既有负缓存的判定时间 |

测试策略：单元测试覆盖价格、匹配、URL 与汇率方向；HTTP mock 覆盖异常、限流和缓存；本地 fixtures 覆盖解析器；API 集成测试覆盖任务状态和持久化；前端组件测试及 Playwright E2E 覆盖主要用户流程。外部 Apple 请求仅用于经允许的低频冒烟验证，不在每次 CI 中扫描全部地区。

## 13. 实施计划与交付物

| 阶段 | 范围 | 交付物及退出标准 |
| --- | --- | --- |
| M0 技术验证 | POC、地区与价格样例、合规核查 | 验证报告、解析样例、地区与货币清单、技术选型确认 |
| M1 核心引擎 | URL、异步抓取、解析、Decimal、汇率、匹配 | 可运行的 CLI、核心模块及单元测试，可完成指定地区比价 |
| M2 MVP 服务化 | SQLite、任务 API、缓存、状态管理 | FastAPI、OpenAPI、数据库迁移、集成测试 |
| M3 MVP 前端 | 查询页、任务页、结果页、矩阵、异常视图 | Nuxt Web 前端、JSON/CSV 导出、E2E 测试、Compose 部署文档；完成 P0 验收 |
| M4 正式增强 | 商品映射、历史趋势、Excel、管理设置 | P1 功能及回归测试 |
| M5 持续监控 | 收藏、定时扫描、降价提醒、多用户、支付成本 | 按独立需求进一步设计和验收 |

### 13.1 MVP 完成定义（Definition of Done）

- 所有 P0 功能实现并通过适用的 AC-01 至 AC-23、AC-25 至 AC-37 测试。
- POC 通过的地区可完成真实页面低频冒烟验证，未验证或不可用的地区有明确状态。
- 前端用户能在不使用 CLI 的情况下完成从应用输入到比价结果及导出的流程。
- CLI 和 REST API 复用同一套价格及汇率规则。
- 发布包含源码、锁文件、数据库迁移、示例配置、Docker Compose、README、接口文档、测试及已知限制。
- 关键安全与数据正确性问题不得遗留为发布阻塞缺陷。

## 14. 风险及待确认事项

| 风险 / 决策项 | 影响 | 应对 |
| --- | --- | --- |
| Apple 前端页面变更 | 解析器可能失效 | 结构化与 DOM 双策略、fixtures、解析版本及异常检测 |
| 自动访问限制 | 部分或全部抓取不可用 | 合规核查、限速、缓存、停止不允许的访问 |
| 地区下架或可售范围变化 | 错误判定零价或长期漏掉重新上架应用 | 保守证据判定、独立状态、短期负缓存及重新验证 |
| 多任务竞争及上游限流 | 队列堆积、重试风暴 | 有界队列、分层配额、公平调度、共享冷却与取消释放 |
| 网页内购列表不完整 | 无法覆盖全部实际内购 | 固定公开页面口径、显示覆盖范围及未展示状态 |
| 缺少稳定商品 ID | 多语言和同名商品匹配风险 | 保守匹配、独立未匹配列表、人工映射 |
| 汇率 Provider 覆盖不足 | 部分地区不能统一换算 | Provider 抽象、可信回退、缺汇率提示 |
| 汇率非实时或日期不一致 | 折算结果存在时效差异 | 保留实际日期与 Provider，明确参考价属性 |
| SQLite 并发写入限制 | 多用户或高负载场景受限 | 短事务、WAL、任务限额，必要时迁移 PostgreSQL |
| 地区及货币策略变更 | 配置过时导致解析错误 | 配置版本化、定期验证、页面可信字段优先 |
| 部署访问公网受限 | 无法实时采集或换汇 | 支持合规出站连接、缓存或离线数据导入扩展 |

首期默认决策：单用户或可信内部网络部署；默认 CNY；Nuxt SPA；SQLite；Frankfurter V2 候选首选；HTTP 抓取优先；不启用 Playwright；不提供账号交易能力。是否启用公网访问、何时引入登录、哪些地区纳入默认组以及是否需要全量商店覆盖，应在 M0 后按验证结果确认。

## 15. 参考资料

以下资料为实现阶段参考入口，具体页面结构、API 版本、支持币种及许可条款需以实施时核实结果为准。

- App Store 示例：[土耳其](https://apps.apple.com/tr/app/juno-new-origins/id6475594930) / [美国](https://apps.apple.com/us/app/id6475594930) / [日本](https://apps.apple.com/jp/app/id6475594930) / [中国大陆（可用性验证）](https://apps.apple.com/cn/app/juno-new-origins/id6475594930)
- Apple 开发者文档：[App Store Connect API](https://developer.apple.com/documentation/appstoreconnectapi)
- Apple 网站访问规则：[robots.txt](https://apps.apple.com/robots.txt)
- 汇率：[Frankfurter](https://frankfurter.dev/)
- 开源解析器候选：[apple-appstore-metadata-extractor](https://pypi.org/project/apple-appstore-metadata-extractor/)；[apple-app-store-scraper](https://github.com/omkarcloud/apple-app-store-scraper)
- 后端：[FastAPI](https://fastapi.tiangolo.com/)；[HTTPX](https://www.python-httpx.org/)；[Babel](https://babel.pocoo.org/)
- 前端：[Nuxt](https://nuxt.com/)；[Element Plus](https://element-plus.org/)；[Apache ECharts](https://echarts.apache.org/)

---

**文档结束**
