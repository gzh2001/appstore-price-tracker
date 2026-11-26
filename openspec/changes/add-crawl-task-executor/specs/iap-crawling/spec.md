## Purpose

由服务端构造并发出单个地区的应用页面请求，逐跳校验重定向，限制响应体大小、跳转次数与超时，让每一次对 Apple 的请求都是可识别、可控、不越界的。

## ADDED Requirements

### Requirement: 请求地址由服务端构造
系统 SHALL 只用识别出的 App ID 和地区代码构造请求地址 `https://apps.apple.com/{地区}/app/id{AppID}`，不带 slug，默认附加语言参数 `l=en`。用户输入中的 slug、查询串与片段 SHALL 不被带入。

#### Scenario: 默认带语言参数
- **WHEN** 为应用 `6475594930` 构造美国地区的请求
- **THEN** 请求地址是 `https://apps.apple.com/us/app/id6475594930?l=en`

#### Scenario: 语言未生效不是错误
- **WHEN** Apple 把请求重定向到不带语言参数的地址
- **THEN** 系统照常跟随并解析页面，同时记录页面实际语言

### Requirement: 逐跳校验重定向
系统 SHALL 不自动跟随重定向。每一次跳转 SHALL 重新检查目标地址，只跟随 `https://apps.apple.com` 下同一地区、同一应用的规范地址；跳转到其他地区、其他应用、非 Apple 域名、明文 HTTP 或带用户信息与端口的主机时 SHALL 停止跟随并判为地区不匹配。

#### Scenario: 省略 slug 的规范跳转
- **WHEN** 请求 `https://apps.apple.com/us/app/id6475594930?l=en` 返回 301，指向同地区同应用、带 slug 的地址
- **THEN** 系统跟随到新地址并取得页面

#### Scenario: 跳到其他地区或其他应用
- **WHEN** 重定向目标的国家代码或 App ID 与请求不一致
- **THEN** 系统不再请求该地址，结果为地区不匹配

#### Scenario: 跳到 Apple 域名之外
- **WHEN** 重定向目标不是 `https://apps.apple.com` 下的地址
- **THEN** 系统不再请求该地址，结果为地区不匹配

### Requirement: 限制跳转次数、响应体大小与超时
系统 SHALL 限制跟随的跳转次数与响应体字节数，单次请求 SHALL 受超时约束。超出限制时 SHALL 明确结束，不把截断的内容当作完整页面。

#### Scenario: 跳转次数超限
- **WHEN** 跳转次数超过配置的上限
- **THEN** 抓取以失败结束，错误码是 `TOO_MANY_REDIRECTS`

#### Scenario: 响应体过大
- **WHEN** 响应体超过配置的字节数上限
- **THEN** 读取在超出上限时停止，抓取以失败结束，错误码是 `RESPONSE_TOO_LARGE`

#### Scenario: 超时
- **WHEN** 请求在超时时间内没有完成
- **THEN** 抓取以失败结束，错误码是 `TIMEOUT`

### Requirement: 每次请求都经过闸门
系统 SHALL 让首次请求、每一次重定向和每一次重试都经过同一个闸门，取得在途许可与速率许可后才发出，响应结束或出错后释放许可。请求 SHALL 带可识别的 User-Agent，不伪装成浏览器。

#### Scenario: 跳转计入限速
- **WHEN** 一次抓取经过两次重定向后取得页面
- **THEN** 闸门被取用三次、释放三次

#### Scenario: 出错时也释放许可
- **WHEN** 请求抛出连接异常
- **THEN** 取得的许可被释放，全局在途数回到零
