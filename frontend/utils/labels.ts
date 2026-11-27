/**
 * 状态到展示文字与色调的对应，只有这一处定义。
 *
 * 文字是必须的，色调只是补充（需求文档 §6.1、§6.10）；分类与接口一一对应，
 * 和 CSV 里的 region_status、price_status 对得上。
 */

import type { MatchMethod, PriceStatusCode, RegionStatusCode, TaskStage, TaskStatusCode } from '~/types/api'

export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'primary' | 'muted' | 'unavailable'

export interface StatusText {
  text: string
  tone: Tone
}

const REGION: Record<RegionStatusCode, StatusText> = {
  PENDING: { text: '等待调度', tone: 'muted' },
  FETCHING: { text: '抓取中', tone: 'primary' },
  RETRY_WAIT: { text: '退避等待', tone: 'warning' },
  SUCCESS: { text: '成功', tone: 'success' },
  PARTIAL_PARSE: { text: '部分解析', tone: 'warning' },
  NO_IAP: { text: '明确无内购', tone: 'info' },
  NOT_LISTED: { text: '未展示', tone: 'warning' },
  UNAVAILABLE: { text: '应用未上架/不可用', tone: 'unavailable' },
  AVAILABILITY_UNKNOWN: { text: '可用性待确认', tone: 'warning' },
  REGION_MISMATCH: { text: '地区不匹配', tone: 'danger' },
  RATE_LIMITED: { text: '限流', tone: 'danger' },
  ACCESS_DENIED: { text: '访问被拒绝', tone: 'danger' },
  PARSE_ERROR: { text: '解析失败', tone: 'danger' },
  NETWORK_ERROR: { text: '网络错误', tone: 'danger' },
  CANCELLED: { text: '已取消', tone: 'muted' },
}

const PRICE: Record<PriceStatusCode, StatusText> = {
  VALID: { text: '正常', tone: 'success' },
  APP_UNAVAILABLE: { text: '应用不可用', tone: 'unavailable' },
  NO_IAP: { text: '无内购', tone: 'info' },
  PRODUCT_UNAVAILABLE: { text: '商品确认不可售', tone: 'warning' },
  PRODUCT_NOT_LISTED: { text: '商品未展示', tone: 'warning' },
  UNKNOWN: { text: '待确认', tone: 'warning' },
  UNMATCHED: { text: '未匹配', tone: 'warning' },
  PARSE_ERROR: { text: '解析异常', tone: 'danger' },
  FX_UNAVAILABLE: { text: '缺汇率', tone: 'warning' },
  FETCH_FAILED: { text: '查询异常', tone: 'danger' },
  CANCELLED: { text: '已取消', tone: 'muted' },
  PENDING: { text: '处理中', tone: 'muted' },
}

const TASK: Record<TaskStatusCode, StatusText> = {
  QUEUED: { text: '排队中', tone: 'muted' },
  RUNNING: { text: '运行中', tone: 'primary' },
  SUCCEEDED: { text: '成功', tone: 'success' },
  PARTIAL_SUCCESS: { text: '部分成功', tone: 'warning' },
  FAILED: { text: '失败', tone: 'danger' },
  CANCELLED: { text: '已取消', tone: 'muted' },
  INTERRUPTED: { text: '已中断', tone: 'danger' },
}

const STAGE: Record<TaskStage, string> = {
  FETCHING: '正在抓取地区价格',
  MATCHING: '正在归并商品',
  CONVERTING: '正在换算汇率',
}

const MATCH: Record<MatchMethod, string> = {
  APPLE_ID: 'ID',
  NORMALIZED_NAME: '名称',
  MANUAL_GROUP: '人工确认',
}

const GROUP: Record<string, string> = {
  asia_pacific: '亚太地区',
  europe: '欧洲',
  americas: '美洲',
}

/** 接口没给出文字时的兜底，按错误码说人话。 */
const ERROR_TEXT: Record<string, string> = {
  QUEUE_FULL: '当前查询任务较多，请稍后重试',
  REGION_CAPACITY_EXCEEDED: '当前查询任务较多，请稍后重试',
  TASK_NOT_FOUND: '任务不存在',
  APP_NOT_FOUND: '应用还没有被查询过',
  RESULT_NOT_FOUND: '任务还没有可比的结果',
  RESULT_NOT_READY: '任务还没有可比的价格',
  INVALID_APP: '请输入合法的 App Store URL 或数字 App ID',
  INVALID_REGION: '地区代码不合法',
  INVALID_CURRENCY: '目标货币不合法',
  NOT_READY: '服务还在启动，请稍后重试',
  EXCHANGE_UNAVAILABLE: '汇率服务暂不可用，请稍后重试',
}

/** 进度里各分类的展示次序与文字：互斥的分类计数，加起来等于已完成。 */
export const PROGRESS_BUCKETS: readonly { key: string; label: string }[] = [
  { key: 'success', label: '成功' },
  { key: 'partial_parse', label: '部分解析' },
  { key: 'no_iap', label: '明确无内购' },
  { key: 'not_listed', label: '未展示' },
  { key: 'unavailable', label: '应用不可用' },
  { key: 'availability_unknown', label: '可用性未知' },
  { key: 'failed', label: '失败' },
  { key: 'cancelled', label: '取消' },
]

export const UNFINISHED_TASK_STATUSES: readonly TaskStatusCode[] = ['QUEUED', 'RUNNING']

/** 首次访问时默认选中的常用地区（需求文档 §6.3），实际以启用清单为准。 */
export const COMMON_REGIONS: readonly string[] = ['cn', 'hk', 'us', 'jp', 'tr', 'in']

/** 链接里的地区：`https://apps.apple.com/jp/app/id123` → `jp`。 */
export function regionOfLink(value: string): string | null {
  const match = /^https:\/\/apps\.apple\.com\/([a-z]{2})\/app\//i.exec(value.trim())
  return match ? match[1].toLowerCase() : null
}

/** 粗略看看像不像 App Store 链接或数字 App ID；最终以服务端的校验为准。 */
export function looksLikeApp(value: string): boolean {
  const text = value.trim()
  return /^\d+$/.test(text) || regionOfLink(text) !== null
}

export function regionStatus(status: RegionStatusCode): StatusText {
  return REGION[status] ?? { text: status, tone: 'muted' }
}

export function priceStatus(status: PriceStatusCode): StatusText {
  return PRICE[status] ?? { text: status, tone: 'muted' }
}

export function taskStatus(status: TaskStatusCode): StatusText {
  return TASK[status] ?? { text: status, tone: 'muted' }
}

export function taskStage(stage: TaskStage | null): string | null {
  return stage === null ? null : (STAGE[stage] ?? stage)
}

export function matchMethod(method: MatchMethod | null): string {
  return method === null ? '—' : (MATCH[method] ?? method)
}

export function storefrontGroup(group: string | null | undefined): string {
  return (group && GROUP[group]) || '其他地区'
}

export function errorText(code: string, message?: string | null): string {
  if (message) {
    return message
  }
  return ERROR_TEXT[code] ?? `请求失败（${code}）`
}

/** 原始价格文本或“—”：缺失的价格不显示成 0。 */
export function rawPrice(price: string | null | undefined): string {
  return price === null || price === undefined || price === '' ? '—' : price
}
