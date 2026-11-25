# M0 技术可行性验证报告

| 项目 | 内容 |
| --- | --- |
| 验证日期 | 2026-11-24 |
| 需求基线 | `reference/appstore-price-tracker-requirements-v1.1.md` §12.1 |
| 对应变更 | `openspec/changes/setup-backend-baseline`（任务 2.2～2.6） |
| 状态 | 技术验证完成。合规项（POC-06）的结论是条款禁止自动化抓取，由用户决定继续，见该节 |

## 结论摘要

公开页面在技术上可以取到内购数据，7 项验证都有了结论，但其中一项是否决性的：

- **技术上可行。** 不登录、低频、可识别身份的普通 HTTP 请求即可取到完整页面；内购数据的位置和格式在 20 个地区、8 个应用上一致。
- **合规上是否决的。** Apple 媒体服务条款把 App Store 列在适用范围内，并禁止用软件或自动化流程抓取。用户在知悉条款后决定继续低频抓取。
- **有四点与需求文档的假设不同，后续设计必须处理**，见下文“对后续设计的影响”。

| 编号 | 验证项 | 结论 |
| --- | --- | --- |
| POC-01 | HTTP 获取内购列表 | 通过 |
| POC-02 | 结构化 JSON | 通过 |
| POC-03 | 商品 ID | 没有商品 ID |
| POC-04 | 语言与地区 | `?l=` 能统一名称语言，但不是总生效 |
| POC-05 | 货币清单 | 20 个候选地区的货币全部核实 |
| POC-06 | 访问合规 | 条款禁止自动化抓取；用户决定继续 |
| POC-07 | 地区不可用证据 | 已形成判定规则 |

## 验证环境与方法

- 验证脚本：`backend/scripts/poc/poc_probe.py`（`fetch` 抓取、`analyze` 提取），原始响应保存在不入库的 `var/poc/`。
- 客户端：HTTPX 0.28.1，HTTP/1.1，不发送 `Accept-Language`，不登录、不带 Cookie。
- User-Agent：`appstore-price-tracker-poc/0.1 (+feasibility check; low frequency)`，不伪装浏览器。
- 请求节奏：相邻请求启动间隔不少于 1 秒，实测最小间隔 1.000 秒。
- 网络：开发机出站经本机代理，出口在美国（Apple 返回 `geo=US`）。
- 请求量：`apps.apple.com` 共 90 次（脚本 87 次、手工探测 3 次），`itunes.apple.com` 22 次（robots.txt 1 次、Lookup 21 次），时间 2026-11-24 05:49～06:26（UTC）。

流程说明：条款核对（POC-06）排在最初 23 次 `apps.apple.com` 请求之后才执行。按需求文档的意图合规核查应当先行，这是本次验证的流程失误。条款结论出来后曾停止请求，待用户决定（2026-11-24）后才恢复。

## POC-01：HTTP 获取内购列表

**结论：通过。**

不带登录态，使用 HTTPX 默认 User-Agent 或可识别的工具 User-Agent，应用页面都返回完整 HTML，两者取到的页面大小一致。45 个目标里，应用在该地区可用时全部是“301 → 200”：省略 slug 的地址 `/{地区}/app/id{AppID}` 被重定向到带 slug 的规范地址，重定向前后地区代码与 App ID 不变，页面 630 KB～1.1 MB。

未验证：不带代理的网络、更高的请求频率、限流（429）与拒绝访问（403）时的响应特征。本次没有遇到 429 或 403。

## POC-02：结构化 JSON

**结论：通过。数据路径在 20 个地区、8 个应用上一致。**

页面内嵌一个 `id="serialized-server-data"` 的 JSON 脚本，相关字段如下（相对该 JSON 的根）：

| 字段 | 含义 |
| --- | --- |
| `data[0].data.title` | 应用名称 |
| `data[0].data.canonicalURL` | 规范地址（不带查询串） |
| `data[0].data.titleOfferDisplayProperties.hasInAppPurchases` | 应用是否有内购（布尔值） |
| `data[0].data.titleOfferDisplayProperties.isFree`、`priceFormatted` | 应用自身是否免费、标价文本 |
| `data[0].data.shelfMapping.information.items[]` | Information 区块，每项含 `title`、`summary`、`items` |

内购区块是 `information.items` 中含有 `textPair` 子项的那一项，其 `summary` 为 “Yes”，`items` 为若干个 `$kind: "textPair"` 加末尾一个 `$kind: "button"`（Learn More 链接）。每个 `textPair` 只有 `leadingText`（商品名）和 `trailingText`（价格文本）。

内嵌 JSON 里**没有**数值金额、货币代码或商品标识。金额和货币只能从价格文本解析。

区块标题随商店的默认语言本地化，定位时必须按结构，不能按标题文字：

| 语言 | 区块标题 | 语言 | 区块标题 |
| --- | --- | --- | --- |
| 英语 | In-App Purchases | 韩语 | 앱 내 구입 |
| 简体中文 | App内购买 | 德语 | In-App-Käufe |
| 繁体中文 | App內購買 | 俄语 | Встроенные покупки |
| 日语 | アプリ内購入 | 葡萄牙语 | Compras dentro do app |

渲染后的 DOM 可作回退路径：Information 列表是一个 `<dl>`，每项为 `<div><dt>区块标题</dt><dd>…</dd></div>`；内购项的 `<dd>` 内是 `<details><summary>Yes</summary><ul>`，每个 `<li>` 里是两个 `<span>`（名称、价格）。类名是 Svelte 生成的哈希值，不稳定，回退解析器应依赖 `dt` 文本与结构。

页面的实际语言写在 `<html lang="…">` 里（如 `en-US`、`ja`、`zh-Hant-TW`）。

## POC-03：商品 ID

**结论：公开页面数据中没有商品 ID。**

内购条目只有名称和价格文本，跨地区没有可用于归并的标识。由此产生四个必须在后续设计中处理的事实：

1. **商品名可能被本地化。** Pokémon GO 的同一商品在美区叫 “100 PokéCoins”，在日区叫 “100 ポケコイン”。Juno 的商品名在所有地区完全一致。
2. **同一地区会出现同名不同价。** Pokémon GO 美区有两条 “Event Ticket”（$4.99 与 $1.99），土区也有两条。这对应 FR-06“同一地区存在重复名称时不自动合并”，这类条目必须归为未匹配。
3. **同一地区会出现完全相同的条目。** 哔哩哔哩国区有 3 条一模一样的 “连续包月大会员=¥15.00”。
4. **同一份列表里会混用语言。** 微信国区同时有 “微信豆7个” 和 “21 WeBeans”。

另外，公开列表不完整：Pokémon GO 只列出 10 条，三个地区的 10 条互不相同。公开列表数量不能当作应用全部内购数量。名称文本可能带首尾空白（日区 “1,200 ポケコイン ” 末尾有一个空格），标准化时要去掉。

## POC-04：语言与地区

**结论：`?l=` 参数能统一商品名的语言，但只在语言可用时生效，必须检查页面实际语言。**

| 请求 | `<html lang>` | 结果 |
| --- | --- | --- |
| 日区 Pokémon GO，`?l=en` | `en-US` | 名称变为英文（“100 PokéCoins”），跳转目标保留为 `?l=en-US` |
| 韩区 Pokémon GO，`?l=en` | `en-GB` | 名称变为英文；价格仍是全角韩元写法（`￦1,100`） |
| 美区 Pokémon GO，`?l=zh-Hans` | `zh-Hans-CN` | 生效；价格写成 `US$0.99` |
| 美区 Pokémon GO，`?l=ja` | `en-US` | 被忽略，跳转时查询串被丢弃，页面与默认完全相同 |
| 美区 Juno，`?l=de`、`l=en-GB`、`l=xx` | `en-US` | 被忽略，同上 |

要点：

- 请求带 `?l=en` 时，301 的目标地址会带上规范化后的语言（`l=en-US` 或 `l=en-GB`）；语言不可用时目标地址不带查询串。跳转校验必须允许查询串被改写或丢弃，只校验主机、地区代码与 App ID。
- **价格文本的符号随页面语言变化。** 台湾默认是 `$90.00`，加 `l=en` 后是 `NT$90.00`；美区默认 `$0.99`，`l=zh-Hans` 后是 `US$0.99`。
- 规范地址中的 slug 随商店语言变化（Spotify 美区是 `spotify-music-and-podcasts`，日区是日文的百分号编码；Pokémon GO 是 `pok%C3%A9mon-go`）。slug 不能作为标识。
- 不带 `Accept-Language` 时，各商店的默认语言见 POC-05 的表。

## POC-05：货币清单

**结论：20 个候选地区的货币全部核实，每个都有两份证据。**

证据一：该地区页面的内购价格文本；证据二：iTunes Lookup 接口返回的 `currency` 字段。

可用性：20 个候选地区都有能返回 200 的应用页面。Juno 覆盖除中国大陆外的 19 个地区；中国大陆用 QQ、微信、哔哩哔哩、支付宝核实。Juno 本身在中国大陆不可用（404）。

| 地区 | 页面默认语言 | 区块标题 | 价格样例 | Lookup 货币 |
| --- | --- | --- | --- | --- |
| cn | zh-Hans-CN | App内购买 | ¥10.00 | CNY |
| hk | zh-Hant-HK | App 內購買 | HK$ 8.00 | HKD |
| tw | zh-Hant-TW | App內購買 | $90.00 | TWD |
| jp | ja | アプリ内購入 | ¥150 | JPY |
| kr | ko | 앱 내 구입 | ￦4,400 | KRW |
| in | en-GB | In-App Purchases | ₹ 99 | INR |
| br | pt-BR | Compras dentro do app | R$ 19,90 | BRL |
| id | en-GB | In-App Purchases | Rp 59ribu | IDR |
| vn | en-GB | In-App Purchases | 29.000đ | VND |
| ph | en-GB | In-App Purchases | ₱ 49.00 | PHP |
| my | en-GB | In-App Purchases | RM4.90 | MYR |
| th | en-GB | In-App Purchases | ฿29.00 | THB |
| pk | en-GB | In-App Purchases | Rs 300.00 | PKR |
| gb | en-GB | In-App Purchases | £2.99 | GBP |
| de | de-DE | In-App-Käufe | 0,99 € | EUR |
| tr | en-GB | In-App Purchases | ₺49,99 | TRY |
| ru | ru | Встроенные покупки | 99,00 ₽ | RUB |
| ua | en-GB | In-App Purchases | 0,99 USD | USD |
| au | en-AU | In-App Purchases | $4.99 | AUD |
| us | en-US | In-App Purchases | $0.99 | USD |

页面里没有任何货币代码字段，货币只能靠价格文本里的符号加地区配置来确定。有几处需求文档的测试样例与实际页面不同：

- **`$` 不等于美元。** 美区是 USD，澳区是 AUD，台湾是 TWD（`$90.00`），香港是 `HK$`。
- **地区与货币不是一一对应。** 乌克兰商店用美元（`0,99 USD`，逗号小数）。
- **`¥` 有两种小数位。** 日元是 `¥150`（无小数），人民币是 `¥1.00`（两位小数）。
- **印尼是紧凑写法。** 实际是 `Rp 59ribu`（ribu 是“千”），不是样例里的 `Rp 15.000`。
- **韩元符号是全角字符** `￦`（U+FFE6），不是样例里的 `₩`（U+20A9）。
- `Rs`（巴基斯坦）、`RM`（马来西亚）、`₹`（印度）等前缀符号后可能带空格。

`config/storefronts.yaml` 的 20 个地区因此全部启用，`verified_at` 为 2026-11-24。乌克兰的默认货币已由候选值 UAH 改为 USD。

汇率提供方：`GET https://api.frankfurter.dev/v2/rates?base=CNY&quotes=…` 返回 200，返回体是数组，每条含 `date`、`base`、`quote`、`rate`。20 个地区一共用到 19 种货币（人民币为基准），一次请求的 19 个币种全部返回，且各币种的 `date` 不完全相同。这是初步结果：只验证了接口形态与一次覆盖，没有验证历史日期、服务限额与许可条件。`rate` 以 JSON 数字返回，解析时必须转成 `Decimal`。

## POC-06：访问合规

**结论：条款禁止自动化抓取。用户在知悉后决定继续低频抓取。**

robots.txt 允许应用页面。`https://apps.apple.com/robots.txt` 对 `User-agent: *` 禁止的路径：

```text
Disallow: /WebObjects/*
Disallow: /api/*
Disallow: /includes/*
Disallow: /v1/*
Disallow: */search?*
```

条款不允许。Apple 媒体服务条款（`https://www.apple.com/legal/internet-services/itunes/us/terms.html`）A 节 INTRODUCTION 把 App Store 明确列在适用范围内：

> This Agreement governs your use of Apple's services ("Services") through which you can buy, get, license, rent or subscribe to content, Apps (as defined below), and other in-app services (collectively, "Content"). … Examples of Services include, where available, App Store, Subscriptions (as defined below), Apple Arcade, Apple Books, Apple Fitness+, Apple Games, Game Center, Apple Music, Apple News, Apple One, Apple Podcasts, Apple Sports, Apple TV, iTunes, and Shazam.

同一节还写道 “You may use the Services and Content only for personal, noncommercial purposes”。F 节（Services and Content Usage Rules，All Services）原文：

> You may not use any software, device, automated process, or any similar or equivalent manual process to scrape, copy, or perform measurement, analysis, or monitoring of, any portion of the Content or Services. Additionally, you may not use the Services, Content, or any outputs from the Services or Content, to train, fine-tune, or improve any artificial intelligence model or other software.

条款措辞同时禁止自动化流程与“类似或等同的手工流程”。它对未登录访客是否具有约束力属于法律判断，本报告不作结论。

**用户的决定（2026-11-24）：** 在看到上述条款后，决定继续以低频方式抓取，风险由用户承担。当时给出的理由是“App Store 不属于媒体服务”，这个理由与条款原文不符，已向用户说明。据此，后续变更继续实施，并遵守以下约束：

- 保持低频、使用可识别的 User-Agent，不伪装浏览器。
- 遇到 403、429 时停止并退避，不轮换身份或代理绕过限制。
- 不请求 robots.txt 禁止的路径，数据只取自应用页面 HTML。

需求文档 §1.2 仍写着“自动化访问不被允许时停止对应采集方式”，与上述决定不一致。该文档是用户的需求基线，本报告没有修改它。

## POC-07：地区不可用证据

**结论：已形成判定规则。单独的 404 不足以判定，需要佐证。**

“应用在该地区不可用”（Juno 国区、Spotify 国区）与“应用不存在”（`id9999999999`）返回的是**逐字节相同**的 HTTP 404 通用空壳页：没有内嵌 JSON，没有跳转。所以 404 本身分不清这两种情况，与需求文档 §5.3 的默认规则一致。

iTunes Lookup 接口（`https://itunes.apple.com/lookup?id={AppID}&country={地区}`）可以作为独立佐证。它是 Apple 公开的接口，返回 JSON：

| 查询 | `resultCount` |
| --- | --- |
| Juno，`country=us` | 1（含 `trackName`、`sellerName`、`currency` 等元数据） |
| Juno，`country=cn` | 0 |
| 不存在的 ID，`country=us` | 0 |

它的 robots.txt 只禁止 `/*/lookup?`（带地区段的路径），不带地区段的 `/lookup?` 不在禁止之列。其使用条款没有单独核对。

判定规则：

| 证据 | 判定 |
| --- | --- |
| 目标地区返回 200 且含内嵌 JSON | 应用可用，按页面内容判定 `SUCCESS`、`NO_IAP`、`NOT_LISTED` 等 |
| 目标地区返回 404 空壳页，且同一 App ID 在同任务的至少一个其他地区返回 200 | `UNAVAILABLE`，证据类型记为“其他地区可用” |
| 目标地区返回 404 空壳页，且 Lookup 显示该 App ID 在别的地区存在、在目标地区为 0 | `UNAVAILABLE`，证据类型记为“Lookup 佐证” |
| 目标地区返回 404 空壳页，没有任何证据表明该 App ID 存在 | `AVAILABILITY_UNKNOWN` |
| 403、429、5xx、超时 | 对应的错误状态，不作为不可用的证据 |

`UNAVAILABLE` 只表示当前目标商店不可用，不区分从未上架、已下架或其他商业原因。

## 6 项待回填结论

| 结论 | 状态 | 内容 |
| --- | --- | --- |
| 内购数据取自内嵌 JSON 还是 DOM | 已明确 | 内嵌 JSON 的 Information 区块（`textPair`）；DOM 结构已记录，可作回退 |
| 页面是否提供跨地区稳定的商品 ID | 已明确 | 没有。只能靠名称匹配与人工分组，且必须处理本地化名称、同名不同价和完全相同的条目 |
| `?l=` 能否统一页面语言 | 已明确 | 能把商品名统一为英文，但只在语言可用时生效；要读取 `<html lang>` 确认；价格符号会随之变化 |
| 首批地区的实际标价货币与汇率覆盖 | 已明确 | 20 个地区的货币全部核实；Frankfurter V2 接口形态已确认，历史日期、限额与许可未验证 |
| 自动访问的合规结论 | 已明确 | robots.txt 允许；条款禁止自动化抓取；用户决定继续低频抓取 |
| 应用在目标地区不可用时的判定规则 | 已明确 | 404 空壳页加佐证（其他地区可用或 Lookup）判 `UNAVAILABLE`，否则 `AVAILABILITY_UNKNOWN` |

对 `NO_IAP` 与 `PRODUCT_UNAVAILABLE` 两个状态：

- `NO_IAP` 有明确证据来源：页面内嵌 JSON 的 `titleOfferDisplayProperties.hasInAppPurchases` 为 false 时，Information 区块确实没有内购小节（Spotify 的 3 个地区页面、Wikipedia）；为 true 时有内购小节。可以用它区分“明确无内购”与“未展示”。
- `PRODUCT_UNAVAILABLE` 没有找到证据来源。公开页面只列出可购买的商品。P0 中该状态只作保留值。

## 解析样例

位于 `backend/tests/fixtures/poc/`，来源与用途见该目录的 README。22 个从真实页面裁出的最小片段（约 6～10 KB，原始页面 630 KB～1.1 MB）、1 个原样保留的 404 空壳页和 2 个合成样例。它们只反映抓取当日的页面结构，断言应针对结构与格式。

## 地区与货币清单

`config/storefronts.yaml` 收录需求文档 §5.2 的 20 个候选地区，全部已验证并启用，`verified_at` 为 2026-11-24，货币见 POC-05 的表。

## 技术选型确认

| 项 | 需求文档 §4.1 | M0 结论 |
| --- | --- | --- |
| Python | 3.12 | 采用 >= 3.13：仓库原约束即为 3.13，开发解释器用 `.python-version` 钉为 3.13 |
| FastAPI、Pydantic | 采用 | 采用；Pydantic 2.14 已用于配置与地区清单校验 |
| HTTP 客户端 | HTTPX | 采用；HTTP/1.1 即可取得完整页面，默认 User-Agent 也被接受 |
| 页面解析 | 优先结构化数据，DOM 回退 | 内嵌 JSON 用标准库即可解析；DOM 回退需要 HTML 解析库，在后续变更中选定 |
| 数值处理 | Decimal、Babel | `Decimal` 采用。价格格式要按“货币的小数位加分隔符规则”解析，不能只依赖地区区域设置：乌克兰用英语格式标美元、印尼有 `ribu` 写法。Babel 是否够用在后续变更中对样例验证 |
| 汇率 | Frankfurter V2 首选 | 接口可用；历史日期、限额与许可未验证 |
| 重试与限速 | Tenacity、aiolimiter | 未评估 |
| CLI、前端、部署 | Typer、Rich、Nuxt、Docker Compose | 未评估，不属于 M0 验证项 |

本变更选定的基础工具：uv、hatchling、pytest 9、ruff 0.17。

## 对后续设计的影响

以下是验证得出、需求文档没有写到或写得不准确的事实：

1. **货币靠符号加地区确定。** 符号有歧义时（`$`、`¥`、`Rs`）以地区清单里已验证的默认货币为准；符号与地区默认货币冲突时（如乌克兰的 `USD`）以页面为准并记录。
2. **价格解析要覆盖比样例更多的格式。** 全角 `￦`、`ribu`、随语言变化的 `US$`、`NT$`。
3. **商品匹配以名称为主，人工分组是必需功能。** 建议抓取时带 `?l=en` 统一名称语言，并记录页面实际语言；`l` 未生效时名称可能是本地化的，留给人工分组处理。
4. **请求地址不带 slug。** 用户要求能省略就省略：请求 `/{地区}/app/id{AppID}`，返回给前端的来源地址也用这个形式；301 到带 slug 的地址属于正常跳转。
5. **人工分组提前到 P0。** 用户要求对无法匹配的内购提供手动分组。

## 已知限制

- 样本有限：8 个应用、20 个地区、单一时间点。结论只说明“在这些样本上成立”。
- 请求经美国出口的代理，且未发送 `Accept-Language`。其他网络环境下的默认语言、重定向和可用性可能不同。
- 没有观察到 403、429、5xx 的真实响应，这些状态的识别规则要到遇到时才能验证。
- 所有页面结构结论都有时效性，Apple 调整页面后需要重新验证。
