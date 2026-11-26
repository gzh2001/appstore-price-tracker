## Purpose

管理一次比价查询任务从提交到结束的全过程：排队、运行、进度、取消、超时、重试与中断恢复，并把采集与比价的结果可靠地保存下来。

## ADDED Requirements

### Requirement: 任务状态与阶段
任务 SHALL 具有 `QUEUED`、`RUNNING`、`SUCCEEDED`、`PARTIAL_SUCCESS`、`FAILED`、`CANCELLED`、`INTERRUPTED` 七种状态，运行时 SHALL 记录 `FETCHING`、`MATCHING`、`CONVERTING` 等阶段。提交后 SHALL 立即返回任务标识与固化的地区集合。

#### Scenario: 提交后立即返回
- **WHEN** 提交一个任务
- **THEN** 立即得到任务标识，状态是 `QUEUED`，地区集合是去重后的请求地区

### Requirement: 进度互斥且与总数对账
任务进度 SHALL 按等待调度、正在抓取、等待重试、已完成四类计数，四类互斥，之和等于请求地区数。

#### Scenario: 进度对账
- **WHEN** 任务运行到一半
- **THEN** 等待调度、正在抓取、等待重试、已完成之和等于请求地区数

### Requirement: 任务结果的判定
全部地区都得到可判定结果（成功解析、明确无内购、内购未展示或确认不可用）时任务为 `SUCCEEDED`；至少有一个可判定结果但还有抓取、解析、可用性不明或换算异常时为 `PARTIAL_SUCCESS`；没有任何可判定结果时为 `FAILED`。全部地区都确认不可用时 SHALL 仍是 `SUCCEEDED`，并标记 `NO_COMPARABLE_PRICES`。

#### Scenario: 一个地区超时，其他地区成功
- **WHEN** 四个地区里有一个超时，三个解析成功
- **THEN** 任务为 `PARTIAL_SUCCESS`，三个地区的价格照常可比

#### Scenario: 全部确认不可用
- **WHEN** 所选地区全部被判定为不可用
- **THEN** 任务为 `SUCCEEDED`，结果标记 `NO_COMPARABLE_PRICES`，进度是 100%

#### Scenario: 全部失败
- **WHEN** 所有地区都是网络错误
- **THEN** 任务为 `FAILED`

### Requirement: 协作式取消
取消排队中的任务 SHALL 立即释放它的队列与地区容量。取消运行中的任务 SHALL 停止发出新的请求、结束在途请求与退避等待，并保留已经完成地区的结果。

#### Scenario: 取消排队中的任务
- **WHEN** 一个排队中的任务被取消
- **THEN** 它的状态变为 `CANCELLED`，所有地区都是 `CANCELLED`

#### Scenario: 取消运行中的任务
- **WHEN** 一个运行中的任务被取消
- **THEN** 它的状态变为 `CANCELLED`，已完成地区的结果原样保留，其余地区为 `CANCELLED`

### Requirement: 任务超时
任务运行超过配置的超时时间（默认 900 秒）后，系统 SHALL 停止调度、结束在途请求，并把未完成的地区标为 `NETWORK_ERROR`，错误码 `TASK_DEADLINE_EXCEEDED`；已知处于限流冷却的保留 `RATE_LIMITED`。

#### Scenario: 超时
- **WHEN** 任务运行超过超时时间而仍有地区未完成
- **THEN** 未完成的地区标为 `NETWORK_ERROR`，任务按已完成的地区给出结果

### Requirement: 重试与重新检查
重试失败地区 SHALL 创建一个关联原任务的新任务，只包含出错的地区，原任务保持不变；重试 SHALL 不包含已确认不可用、明确无内购与内购未展示的地区。重新检查不可用地区 SHALL 创建一个强制刷新的新任务。

#### Scenario: 重试失败地区
- **WHEN** 对一个有出错地区的任务发起重试
- **THEN** 新任务的 `parent_task_id` 指向原任务，只包含出错地区，原任务不变

#### Scenario: 没有可重试的地区
- **WHEN** 任务里没有出错的地区
- **THEN** 不创建新任务，并说明没有需要重试的地区

### Requirement: 重启恢复
服务重启后，系统 SHALL 把遗留的未完成任务标记为 `INTERRUPTED`，它们未完成的地区标记为 `CANCELLED`。

#### Scenario: 重启
- **WHEN** 服务启动时库里有状态为 `QUEUED` 或 `RUNNING` 的任务
- **THEN** 这些任务变为 `INTERRUPTED`，未完成的地区变为 `CANCELLED`

### Requirement: 缓存命中展示原采集时间
命中价格缓存时，系统 SHALL 展示原来的采集时间，SHALL 不制造新的历史价格点。

#### Scenario: 重复查询命中缓存
- **WHEN** 有效期内再次查询同一应用的同一地区
- **THEN** 新任务引用原来的采集记录，采集时间是原来的时间，价格快照的条数不变

### Requirement: 保存比价结果
任务完成后，系统 SHALL 保存这次比价用到的标准商品、汇率批次与比价版本，以及每个地区的衍生结果和未匹配清单。价格快照 SHALL 记录采集当时的首次匹配结论，之后的重新归并只产生新的比价版本。

#### Scenario: 任务完成后的数据
- **WHEN** 一个任务成功完成
- **THEN** 库里有它的比价版本、各地区的比价条目与未匹配清单，价格快照带有首次匹配的结论

#### Scenario: 人工分组变化后重新比价
- **WHEN** 调整人工分组后对同一批价格重新比价
- **THEN** 产生新的比价版本，原有快照与版本不变

### Requirement: 运行指标
系统 SHALL 提供运行中的任务数、排队任务数、Apple 在途请求数、请求启动速率、重试次数、冷却剩余时间与缓存命中次数。

#### Scenario: 查看指标
- **WHEN** 任务运行中查看指标
- **THEN** 能看到上述各项的当前值
