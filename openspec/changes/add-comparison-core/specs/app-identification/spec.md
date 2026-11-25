## Purpose

让用户直接粘贴 App Store 链接或数字 App ID，由系统识别出应用，并由服务端构造规范的请求地址。用户输入本身永远不会被当作请求目标。

## ADDED Requirements

### Requirement: 接受三种输入形式
系统 SHALL 接受完整链接（带 slug）、省略 slug 的链接和纯数字 App ID 三种输入并提取出 App ID。链接形式 SHALL 另行提取地区代码，slug 可选。输入首尾的空白 SHALL 被忽略。

#### Scenario: 三种输入识别为同一应用
- **WHEN** 用户依次输入 `https://apps.apple.com/tr/app/juno-new-origins/id6475594930`、`https://apps.apple.com/us/app/id6475594930` 和 `6475594930`
- **THEN** 三者的 App ID 都是 `6475594930`，前两者的地区代码分别是 `tr` 和 `us`，第三者没有地区代码

#### Scenario: 链接带有查询串或片段
- **WHEN** 用户输入的链接带有 `?platform=iphone` 或 `#see-all/reviews`
- **THEN** 系统照常识别出 App ID 与地区代码

#### Scenario: 地区代码大小写不敏感
- **WHEN** 用户输入的链接地区部分写作 `US`
- **THEN** 提取出的地区代码为 `us`

### Requirement: 拒绝不合法的输入
系统 SHALL 只接受 `https://apps.apple.com` 域名下的链接和纯数字 App ID。其他协议、其他主机、带用户信息或端口的主机、路径不符合 `/{地区}/app/[slug/]id{AppID}` 形式的链接，以及含非数字字符的 ID，SHALL 被拒绝并给出可读原因，系统不得从中猜测出任何请求目标。

#### Scenario: 非 Apple 域名
- **WHEN** 用户输入 `https://example.com/us/app/id6475594930`
- **THEN** 输入被拒绝，错误说明只接受 App Store 链接或数字 App ID

#### Scenario: 伪装成 Apple 域名的地址
- **WHEN** 用户输入 `https://apps.apple.com.evil.example/us/app/id1`、`https://apps.apple.com@evil.example/us/app/id1` 或 `https://evil.example/apps.apple.com/us/app/id1`
- **THEN** 输入被拒绝

#### Scenario: 明文 HTTP
- **WHEN** 用户输入 `http://apps.apple.com/us/app/id6475594930`
- **THEN** 输入被拒绝，错误说明只接受 https

#### Scenario: 带端口或用户信息
- **WHEN** 用户输入 `https://user:pass@apps.apple.com/us/app/id6475594930` 或 `https://apps.apple.com:8443/us/app/id6475594930`
- **THEN** 输入被拒绝

#### Scenario: 非法 ID
- **WHEN** 用户输入 `64abc75594930`、空字符串或只有一个空白
- **THEN** 输入被拒绝

#### Scenario: 路径不符合约定
- **WHEN** 用户输入 `https://apps.apple.com/us/iphone/story/id1436214772` 或 `https://apps.apple.com/us/app/id6475594930/extra`
- **THEN** 输入被拒绝

### Requirement: 由服务端构造请求地址
系统 SHALL 只用识别出的 App ID 和指定的地区代码构造请求地址，形式为 `https://apps.apple.com/{地区}/app/id{AppID}`，不带 slug，可附加语言参数。用户输入中的 slug、查询串和其他部分 SHALL 不被带入请求地址。

#### Scenario: 为指定地区构造地址
- **WHEN** 用户输入的是土耳其地区的链接，系统为其构造美国地区的请求地址
- **THEN** 请求地址是 `https://apps.apple.com/us/app/id6475594930`

#### Scenario: 带语言参数
- **WHEN** 构造地址时指定语言 `en`
- **THEN** 请求地址是 `https://apps.apple.com/us/app/id6475594930?l=en`

#### Scenario: 用户输入的 slug 不被带入
- **WHEN** 用户输入的链接带有 slug `juno-new-origins` 和查询串 `?platform=iphone`
- **THEN** 构造出的请求地址既不含该 slug，也不含该查询串

#### Scenario: 地区代码必须是两位字母
- **WHEN** 构造地址时地区代码是 `usa` 或 `u1`
- **THEN** 系统拒绝构造并给出可读原因
