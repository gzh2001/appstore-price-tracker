import { describe, expect, test } from 'vitest'

import type { PriceStatusCode, RegionStatusCode, TaskStatusCode } from '~/types/api'

import {
  PROGRESS_BUCKETS,
  UNFINISHED_TASK_STATUSES,
  errorText,
  matchMethod,
  priceStatus,
  rawPrice,
  regionStatus,
  storefrontGroup,
  taskStage,
  taskStatus,
} from '~/utils/labels'

const REGIONS: RegionStatusCode[] = [
  'PENDING', 'FETCHING', 'RETRY_WAIT', 'SUCCESS', 'PARTIAL_PARSE', 'NO_IAP', 'NOT_LISTED',
  'UNAVAILABLE', 'AVAILABILITY_UNKNOWN', 'REGION_MISMATCH', 'RATE_LIMITED', 'ACCESS_DENIED',
  'PARSE_ERROR', 'NETWORK_ERROR', 'CANCELLED',
]

const PRICES: PriceStatusCode[] = [
  'VALID', 'APP_UNAVAILABLE', 'NO_IAP', 'PRODUCT_UNAVAILABLE', 'PRODUCT_NOT_LISTED', 'UNKNOWN',
  'UNMATCHED', 'PARSE_ERROR', 'FX_UNAVAILABLE', 'FETCH_FAILED', 'CANCELLED', 'PENDING',
]

const TASKS: TaskStatusCode[] = ['QUEUED', 'RUNNING', 'SUCCEEDED', 'PARTIAL_SUCCESS', 'FAILED', 'CANCELLED', 'INTERRUPTED']

describe('状态文字', () => {
  test('每个地区状态都有文字与色调，文字不是状态码本身', () => {
    for (const status of REGIONS) {
      const shown = regionStatus(status)
      expect(shown.text, status).not.toBe(status)
      expect(shown.text.length, status).toBeGreaterThan(0)
      expect(shown.tone, status).toBeTruthy()
    }
  })

  test('每个价格状态都能与别的区分开', () => {
    const texts = PRICES.map((status) => priceStatus(status).text)
    expect(new Set(texts).size).toBe(PRICES.length)
    for (const status of PRICES) {
      expect(priceStatus(status).text, status).not.toBe(status)
    }
  })

  test('不可用与可用性未知是两种说法', () => {
    expect(regionStatus('UNAVAILABLE').text).toBe('应用未上架/不可用')
    expect(regionStatus('AVAILABILITY_UNKNOWN').text).toBe('可用性待确认')
    expect(priceStatus('APP_UNAVAILABLE').text).toBe('应用不可用')
    expect(priceStatus('FX_UNAVAILABLE').text).toBe('缺汇率')
    expect(priceStatus('FETCH_FAILED').text).toBe('查询异常')
  })

  test('任务状态与阶段', () => {
    for (const status of TASKS) {
      expect(taskStatus(status).text, status).not.toBe(status)
    }
    expect(taskStage('FETCHING')).toBe('正在抓取地区价格')
    expect(taskStage(null)).toBeNull()
    expect(UNFINISHED_TASK_STATUSES).toEqual(['QUEUED', 'RUNNING'])
  })

  test('匹配方式的文字', () => {
    expect(matchMethod('APPLE_ID')).toBe('ID')
    expect(matchMethod('NORMALIZED_NAME')).toBe('名称')
    expect(matchMethod('MANUAL_GROUP')).toBe('人工确认')
    expect(matchMethod(null)).toBe('—')
  })

  test('认不出的状态原样显示，不崩', () => {
    expect(regionStatus('WHATEVER' as RegionStatusCode)).toEqual({ text: 'WHATEVER', tone: 'muted' })
  })
})

describe('进度的分类', () => {
  test('分类与接口的进度对象一一对应，互斥且加起来是已完成', () => {
    const progress = {
      total: 10, completed: 8, success: 3, failed: 1, no_iap: 1, unavailable: 1, availability_unknown: 1,
      not_listed: 0, partial_parse: 1, cancelled: 0, pending: 1, fetching: 1, retry_wait: 0, percent: 80,
    }
    const buckets = PROGRESS_BUCKETS.map((bucket) => bucket.key)

    expect(buckets).toEqual(
      expect.arrayContaining(['success', 'partial_parse', 'no_iap', 'not_listed', 'unavailable', 'availability_unknown', 'failed', 'cancelled'])
    )
    expect(buckets).toHaveLength(8)
    expect(new Set(buckets).size).toBe(8)
    expect(buckets.reduce((sum, key) => sum + (progress as Record<string, number>)[key], 0)).toBe(progress.completed)
  })
})

describe('地区分组', () => {
  test('已知的分组有中文名，其余归入其他', () => {
    expect(storefrontGroup('asia_pacific')).toBe('亚太地区')
    expect(storefrontGroup('europe')).toBe('欧洲')
    expect(storefrontGroup('americas')).toBe('美洲')
    expect(storefrontGroup('martia')).toBe('其他地区')
    expect(storefrontGroup(null)).toBe('其他地区')
  })
})

describe('错误文字', () => {
  test('优先用服务端给的文字', () => {
    expect(errorText('ANYTHING', '服务端的话')).toBe('服务端的话')
  })

  test('没有文字时按错误码兜底', () => {
    expect(errorText('QUEUE_FULL')).toBe('当前查询任务较多，请稍后重试')
    expect(errorText('TASK_NOT_FOUND')).toBe('任务不存在')
    expect(errorText('NEVER_SEEN')).toBe('请求失败（NEVER_SEEN）')
  })
})

describe('原始价格', () => {
  test('缺失是破折号', () => {
    expect(rawPrice('$1.99')).toBe('$1.99')
    expect(rawPrice(null)).toBe('—')
    expect(rawPrice('')).toBe('—')
  })
})
