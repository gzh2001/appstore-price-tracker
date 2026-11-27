/**
 * 对外的展示格式。金额只是原样加上货币代码，不重算、不舍入。
 */

const SPACE = '\u202f' // 窄不断行空格：金额和货币代码不会被拆到两行

/** 金额加货币代码；缺失时是破折号，不是 0。 */
export function formatAmount(amount: string | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined || amount === '') {
    return '—'
  }
  return currency ? `${amount}${SPACE}${currency}` : amount
}

const pad = (value: number): string => String(value).padStart(2, '0')

function parse(iso: string | null | undefined): Date | null {
  if (!iso) {
    return null
  }
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : date
}

/** ISO 8601 的 UTC 时间 → 浏览器本地时间，精确到分钟。 */
export function formatTime(iso: string | null | undefined): string {
  const date = parse(iso)
  if (date === null) {
    return '—'
  }
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** ISO 8601 的日期部分（接口已经按 UTC 给出了日期，不再换时区）。 */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) {
    return '—'
  }
  return iso.slice(0, 10)
}

/** 一组时间里最早与最晚的一个，用于“采集时间范围”。 */
export function timeRange(values: readonly (string | null | undefined)[]): string {
  const times = values.filter((value): value is string => Boolean(value)).sort()
  if (times.length === 0) {
    return '—'
  }
  const first = formatTime(times[0])
  const last = formatTime(times[times.length - 1])
  return first === last ? first : `${first} ～ ${last}`
}
