## Purpose

按证据判定应用在一个地区是否可用，把“应用在该地区不可用”与“这次没抓到”分开，并用独立的负缓存避免反复请求已经确认不可用的地区。

## ADDED Requirements

### Requirement: 按页面内容判定
取得 200 响应时，系统 SHALL 按页面解析结果判定：全部条目解析成功为 `SUCCESS`，部分条目缺失为 `PARTIAL_PARSE`，明确无内购为 `NO_IAP`，内购未展示为 `NOT_LISTED`，页面结构无法识别为 `PARSE_ERROR`。解析失败 SHALL 不被判成没有内购。

#### Scenario: 结构变化的页面
- **WHEN** 某地区返回 200，但页面既没有内嵌数据也没有可识别的列表
- **THEN** 该地区为 `PARSE_ERROR`，不是 `NO_IAP`

### Requirement: 404 需要佐证
返回 404 或 410 时，系统 SHALL 只有在取得佐证后才判定为 `UNAVAILABLE`：同一应用在同一任务的其他地区返回了 200，或 iTunes Lookup 显示该应用在别的地区存在而在目标地区不存在。没有佐证时 SHALL 判定为 `AVAILABILITY_UNKNOWN`。

#### Scenario: 其他地区可用
- **WHEN** 国区返回 404，而同一任务里美区返回 200
- **THEN** 国区为 `UNAVAILABLE`，证据类型是“其他地区可用”

#### Scenario: Lookup 佐证
- **WHEN** 国区返回 404，任务里没有其他地区返回 200，但 Lookup 显示该应用在美区存在、在国区为 0
- **THEN** 国区为 `UNAVAILABLE`，证据类型是“Lookup 佐证”

#### Scenario: 没有任何佐证
- **WHEN** 国区返回 404，任务里没有其他地区返回 200，Lookup 也给不出佐证
- **THEN** 国区为 `AVAILABILITY_UNKNOWN`，不宣称未上架

### Requirement: 错误不是不可用的证据
403、429、5xx、超时与跨地区跳转 SHALL 判为对应的错误状态，SHALL 不作为应用不可用的证据，也 SHALL 不写入负缓存。

#### Scenario: 各类错误
- **WHEN** 某地区分别返回 403、429、500 或超时，或被重定向到别的地区
- **THEN** 分别判为 `ACCESS_DENIED`、`RATE_LIMITED`、`NETWORK_ERROR`、`NETWORK_ERROR` 与 `REGION_MISMATCH`

### Requirement: 保存判定证据
判定为 `UNAVAILABLE` 时，系统 SHALL 保存证据类型、判定原因、HTTP 状态、请求地址、最终地址与判定时间，SHALL 不为该地区创建价格快照。

#### Scenario: 不可用地区的记录
- **WHEN** 国区被判定为 `UNAVAILABLE`
- **THEN** 采集记录带有证据类型、HTTP 状态与判定时间，该地区没有价格快照

### Requirement: 负缓存
已确认不可用的结果 SHALL 使用独立的负缓存（默认 6 小时，可配置）。命中时 SHALL 不再请求 Apple，并保留原来的判定时间；到期或强制刷新后 SHALL 重新验证。

#### Scenario: 命中负缓存
- **WHEN** 负缓存有效期内再次查询同一应用的同一地区
- **THEN** 不向 Apple 发出该地区的请求，结果引用原来的采集记录，检查时间是原来的时间

#### Scenario: 到期后重新验证
- **WHEN** 负缓存已过期，再次查询该地区，应用已经可以访问
- **THEN** 系统重新请求，该地区正常进入比价

#### Scenario: 强制刷新
- **WHEN** 任务要求强制刷新
- **THEN** 即使负缓存没有过期也重新请求该地区

#### Scenario: 错误不刷新负缓存
- **WHEN** 负缓存期间上游对重新验证返回 403、429 或网络故障
- **THEN** 这次结果按错误状态记录，原有负缓存的判定时间不被改写

### Requirement: 输入地区不可用不影响其他地区
某个地区不可用时，系统 SHALL 继续处理同一任务的其他地区，并从成功的地区取得应用元数据与价格。

#### Scenario: 只有输入链接所在的地区不可用
- **WHEN** 用户提交的是国区链接，而所选地区里的美区、土区可用
- **THEN** 任务不提前终止，美区、土区的价格照常可比
