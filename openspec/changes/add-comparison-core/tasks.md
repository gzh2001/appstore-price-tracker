# Tasks

本变更全部是离线的纯逻辑：不联网（汇率用模拟传输层），不落库。任务按依赖顺序排列，页面样例取自 `backend/tests/fixtures/poc/`。

## 1. 领域词汇与依赖

- [ ] 1.1 新增 `domain.py`，集中定义地区状态、价格状态、归并方法与匹配状态等枚举；验证：`uv run pytest tests/test_domain.py` 通过，覆盖每个枚举的取值，以及比价要用到的几组互斥分类之和等于全部取值。
- [ ] 1.2 通过 uv 添加 `beautifulsoup4`、`lxml`，并为汇率新增配置项（接口地址、提醒间隔、最大间隔、在途上限、超时）；验证：`uv sync --locked` 成功，`config/settings.yaml` 列出新增项且全部等于程序默认值，`uv run pytest tests/test_config.py` 通过。

## 2. 应用识别

- [ ] 2.1 实现 `app_identity.py`：解析三种输入、拒绝非法输入、构造不带 slug 的请求地址；验证：`uv run pytest tests/test_app_identity.py` 通过，覆盖 app-identification 规格的全部场景。

## 3. 页面解析

- [ ] 3.1 实现内嵌 JSON 解析：按结构定位区块、记录页面事实、区分明确无内购、未展示与部分解析；验证：`uv run pytest tests/test_parser.py -k embedded` 通过，样例覆盖英文与非英文标题、名称尾部空格、Learn More 按钮不被当作条目、应用内购标志为真、为假与缺失三种情况。
- [ ] 3.2 实现 DOM 回退与解析失败的判定；验证：`uv run pytest tests/test_parser.py` 通过，覆盖 iap-parsing 规格的全部场景，包括没有内嵌数据只有 DOM、只有内嵌数据没有列表、样式类名变化、空壳页、内嵌数据不是合法 JSON。

## 4. 价格标准化

- [ ] 4.1 实现金额解析：十进制金额、分隔符含义按货币小数位判定、紧凑千位写法、全角字符与各种空白、展示时舍入；验证：`uv run pytest tests/test_pricing.py -k amount` 通过，覆盖需求文档 §5.4 的 8 个样例与实际页面上的 `₺1.499,99`、`¥14,000`、`Rp 59ribu`、`￦4,400`、`Rs 1,300.00`。
- [ ] 4.2 实现货币识别：ISO 代码、无歧义符号、歧义符号与地区可用货币求交集、页面优先并记录异常，以及无法解析的价格保持未解析；验证：`uv run pytest tests/test_pricing.py` 通过，覆盖 price-normalization 规格的全部场景，其中实际写法取自 `tests/fixtures/poc/` 的样例。

## 5. 汇率

- [ ] 5.1 实现提供方接口与 Frankfurter V2 实现：十进制解析、无效汇率视为缺失、错误转成可读原因；验证：`uv run pytest tests/test_exchange.py -k provider` 通过，用模拟传输层覆盖成功、错误状态、无法连接、返回体无法解析、汇率为 0、负数、NaN、Infinity。
- [ ] 5.2 实现汇率服务：按集合批量获取、缓存与有效期、合并相同请求、在途上限、过期提醒与最大间隔；验证：`uv run pytest tests/test_exchange.py` 通过，覆盖 exchange-rates 规格的全部场景，时钟可注入。

## 6. 商品匹配与人工分组

- [ ] 6.1 实现名称标准化与地区内整理：完全相同的条目合并并记录重复次数，同名不同价的整组判为冲突；验证：`uv run pytest tests/test_matching.py -k normalize` 通过，覆盖大小写与空白差异、关键内容不被删除、`tests/fixtures/poc/bilibili_cn.html` 的重复条目与 `tests/fixtures/poc/pokemon_us.html` 的同名不同价。
- [ ] 6.2 实现三级归并、与已有商品同名时不并入、候选提示；验证：`uv run pytest tests/test_matching.py -k cascade` 通过，覆盖 product-matching 规格中除人工分组操作以外的全部场景。
- [ ] 6.3 实现人工分组的数据模型与操作：新建分组、并入已有商品、拒绝重复归属、版本号、变化后重新归并不覆盖旧结果；验证：`uv run pytest tests/test_matching.py -k manual` 通过，覆盖 product-matching 规格中人工分组的全部场景。

## 7. 比价计算

- [ ] 7.1 实现地区价格状态的派生与互斥的范围统计；验证：`uv run pytest tests/test_comparison.py -k status` 通过，覆盖 price-comparison 规格中“地区价格状态”“范围统计互斥”“无有效价格”的全部场景。
- [ ] 7.2 实现排序、最低价与最高价、涨幅、基准差异、筛选与分页；验证：`uv run pytest tests/test_comparison.py` 通过，覆盖 price-comparison 规格的全部场景，包括未舍入值决定排序、零基准、基准地区不可用、筛选不改变最低价、第二页。

## 8. 离线集成

- [ ] 8.1 实现离线链路入口：输入若干地区的页面与汇率，输出各商品的比价结果与未匹配清单；验证：`uv run pytest tests/test_pipeline.py` 通过，端到端覆盖 AC-04、05、06、07、08、09、10、13、14 以及 AC-23 的判定部分，并用 `tests/fixtures/poc/` 里同一应用的 20 个地区样例跑通比价。
- [ ] 8.2 更新根目录 `AGENTS.md` 的目录结构一节，补充本变更新增的模块；验证：文档列出的模块与 `backend/src/appstore_tracker/` 下的实际文件一一对应。

## Workflow follow-up

- 审查通过后用 `openspec-archive-change` 归档本变更。
