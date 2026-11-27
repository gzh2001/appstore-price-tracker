## Purpose

提供命令行查询：通过 REST API 提交任务、等待完成，再按需要筛选、排序并以 JSON 或 CSV 输出。命令行只做 API 客户端，不独立维护抓取、比价与汇率逻辑，也不绕开服务端共享的在途上限与启动速率。

## ADDED Requirements

### Requirement: 提交并等待查询
系统 SHALL 提供 `appstore-price scan <app>`，`<app>` 是 App Store 链接或数字 App ID。地区用 `--regions a,b` 指定，或用 `--all-regions` 取全部启用地区；`--currency` 指定目标货币，`--force-refresh` 要求强制刷新，`--server` 指定服务地址。两者都没有指定地区时 SHALL 以参数错误退出。

#### Scenario: 指定地区查询
- **WHEN** 执行 `appstore-price scan 6475594930 --regions us,gb,jp --currency CNY`
- **THEN** 命令向服务端提交这 3 个地区的任务，等到任务结束，再读取结果

#### Scenario: 没有指定地区
- **WHEN** 既没有 `--regions` 也没有 `--all-regions`
- **THEN** 以退出码 2 结束，并在标准错误输出说明原因，不提交任务

### Requirement: 进度与日志输出
等待期间命令 SHALL 把进度与日志写到标准错误输出。`--format json` 时标准输出 SHALL 只有一个 JSON 文档。

#### Scenario: JSON 模式的输出
- **WHEN** 以 `--format json` 查询
- **THEN** 标准输出的全部内容可以作为一个 JSON 文档解析，进度信息只出现在标准错误输出

### Requirement: 筛选与排序
命令 SHALL 支持 `--product <名称>` 只保留名称包含该文本的商品，`--sort price|price-desc` 按折算价升序或降序排列地区，`--output <文件>` 把结果写入文件而不写到标准输出。

#### Scenario: 筛选商品并导出
- **WHEN** 执行 `appstore-price scan 6475594930 --regions us,gb,jp --product "Remove Ads" --sort price --output prices.csv`
- **THEN** `prices.csv` 只包含名称匹配的商品，地区按折算价升序

### Requirement: 输出格式
`--format json` SHALL 输出任务、地区执行记录、比价结果与未匹配清单组成的 JSON；`--format csv` SHALL 输出与导出接口相同列的 CSV，缺失金额为空字段，并做公式注入防护。`--output` 的扩展名为 `.csv` 时 SHALL 输出 CSV，否则按 `--format` 决定。

#### Scenario: 输出 CSV
- **WHEN** 以 `--format csv` 查询
- **THEN** 第一行是表头，其后每个地区的每个商品一行

### Requirement: 退出码
命令 SHALL 使用约定的退出码：`0` 成功（包括全部地区确认不可用，此时在标准错误输出无有效价格的提示）、`1` 运行失败（任务失败、被取消或中断，或服务端返回错误）、`2` 参数错误、`3` 部分成功、`4` 服务端容量不足（HTTP 429）。

#### Scenario: 部分成功
- **WHEN** 任务以 `PARTIAL_SUCCESS` 结束
- **THEN** 命令输出已经拿到的结果，并以退出码 3 结束

#### Scenario: 全部确认不可用
- **WHEN** 任务以 `SUCCEEDED` 结束且 `result_status` 是 `NO_COMPARABLE_PRICES`
- **THEN** 命令输出地区执行清单，在标准错误输出提示没有有效价格，并以退出码 0 结束

#### Scenario: 容量不足
- **WHEN** 服务端以 429 拒绝提交
- **THEN** 命令以退出码 4 结束，并在标准错误输出带出 `Retry-After` 的秒数
