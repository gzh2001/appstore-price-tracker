import { describe, expect, test } from 'vitest'

import { formatAmount, formatDate, formatTime, timeRange } from '~/utils/format'

const pad = (value: number): string => String(value).padStart(2, '0')

function local(iso: string): string {
  const date = new Date(iso)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

describe('formatAmount', () => {
  test('金额原样加上货币代码', () => {
    expect(formatAmount('0.199', 'CNY')).toBe('0.199\u202fCNY')
    expect(formatAmount('1.99', 'USD')).toBe('1.99\u202fUSD')
  })

  test('没有货币代码时只有金额', () => {
    expect(formatAmount('300', null)).toBe('300')
  })

  test('缺失是破折号，不是 0', () => {
    expect(formatAmount(null, 'CNY')).toBe('—')
    expect(formatAmount(undefined, 'CNY')).toBe('—')
    expect(formatAmount('', 'CNY')).toBe('—')
  })
})

describe('formatTime', () => {
  test('UTC 时间换成浏览器本地时间，精确到分钟', () => {
    const iso = '2026-11-24T12:00:37Z'

    expect(formatTime(iso)).toBe(local(iso))
    expect(formatTime(iso)).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/)
  })

  test('没有时间或认不出的时间', () => {
    expect(formatTime(null)).toBe('—')
    expect(formatTime('不是时间')).toBe('—')
  })
})

describe('formatDate', () => {
  test('只取日期部分', () => {
    expect(formatDate('2026-11-24T12:00:00Z')).toBe('2026-11-24')
    expect(formatDate('2026-11-19')).toBe('2026-11-19')
    expect(formatDate(null)).toBe('—')
  })
})

describe('timeRange', () => {
  test('多个时间取最早与最晚', () => {
    expect(timeRange(['2026-11-24T12:00:00Z', '2026-11-24T09:30:00Z', null, '2026-11-25T00:00:00Z'])).toBe(
      `${local('2026-11-24T09:30:00Z')} ～ ${local('2026-11-25T00:00:00Z')}`
    )
  })

  test('只有一个时间时不写范围', () => {
    expect(timeRange(['2026-11-24T12:00:00Z'])).toBe(local('2026-11-24T12:00:00Z'))
  })

  test('一个都没有', () => {
    expect(timeRange([null, undefined])).toBe('—')
  })
})
