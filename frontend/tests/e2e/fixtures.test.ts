/**
 * 固定响应的完整性：前端页面依赖这些字段与取值，导出脚本或接口变了要能第一时间发现。
 */

import { describe, expect, test } from 'vitest'

import type {
  ComparisonView,
  MatrixView,
  ProductsView,
  StorefrontList,
  TaskView,
  UnmatchedView,
} from '~/types/api'
import { fixture, fixtureNames, fixtureText } from '../helpers/fixtures'
import { PROGRESS_BUCKETS, priceStatus, regionStatus, taskStatus } from '~/utils/labels'

describe('固定响应', () => {
  test('每个 JSON 都能读出来，而且是一个对象', () => {
    const names = fixtureNames()

    expect(names.length).toBeGreaterThan(30)
    for (const name of names) {
      expect(fixture(name), name).toBeTypeOf('object')
    }
  })

  test('地区清单带分组，前端认识的分组都出现过', () => {
    const listing = fixture<StorefrontList>('storefronts')
    const groups = new Set(listing.items.map((item) => item.group))

    expect(listing.enabled_count).toBe(20)
    expect(groups).toEqual(new Set(['asia_pacific', 'europe', 'americas']))
    for (const item of listing.items) {
      expect(item.country_code, JSON.stringify(item)).toMatch(/^[a-z]{2}$/)
      expect(item.name_zh.length, item.country_code).toBeGreaterThan(0)
      expect(item.name_en.length, item.country_code).toBeGreaterThan(0)
    }
  })

  test('任务详情：进度分类互斥，加起来等于已完成；状态都在前端的清单里', () => {
    for (const name of ['task-running', 'task-queued', 'task-finished', 'task-unavailable']) {
      const task = fixture<TaskView>(name)
      const progress = task.progress as unknown as Record<string, number>

      expect(taskStatus(task.status).text, name).not.toBe(task.status)
      expect(PROGRESS_BUCKETS.reduce((sum, bucket) => sum + (progress[bucket.key] ?? 0), 0), name).toBe(progress.completed)
      expect(progress.completed + progress.pending + progress.fetching + progress.retry_wait, name).toBe(progress.total)
    }
  })

  test('比价结果：每个条目的状态都有文字，权威数值都是字符串或 null', () => {
    const view = fixture<ComparisonView>('comparison')

    expect(view.items).toHaveLength(view.pagination.total)
    for (const item of view.items) {
      expect(priceStatus(item.price_status).text, item.country_code).not.toBe(item.price_status)
      expect(regionStatus(item.region_status).text, item.country_code).not.toBe(item.region_status)
      for (const field of ['converted_price', 'amount', 'fx_rate', 'above_min_percent', 'saving_vs_baseline_percent'] as const) {
        const value = item[field]
        expect(value === null || typeof value === 'string', `${item.country_code}.${field}`).toBe(true)
      }
      if (item.price_status === 'VALID') {
        expect(item.converted_price, item.country_code).not.toBeNull()
      } else {
        expect(item.converted_price, item.country_code).toBeNull()
        expect(item.is_lowest, item.country_code).toBe(false)
      }
    }
    // 主场景里各种状态都有，页面上的每种说法都有机会出现
    expect(new Set(view.items.map((item) => item.price_status))).toEqual(
      new Set(['VALID', 'APP_UNAVAILABLE', 'PRODUCT_NOT_LISTED', 'FX_UNAVAILABLE', 'FETCH_FAILED'])
    )
    expect(view.summary.min_regions).toEqual(['us'])
  })

  test('矩阵：每行的单元格与列一一对应，应用不可用的地区整行都是不可用', () => {
    const matrix = fixture<MatrixView>('matrix')

    expect(matrix.columns).toHaveLength(4)
    for (const row of matrix.rows) {
      expect(row.cells, row.country_code).toHaveLength(matrix.columns.length)
      if (row.region_status === 'UNAVAILABLE') {
        expect(row.cells.every((cell) => cell.price_status === 'APP_UNAVAILABLE')).toBe(true)
        expect(row.availability_reason).toBeTruthy()
      }
    }
    // 每一列都恰好有一个最低价
    matrix.columns.forEach((_, index) => {
      expect(matrix.rows.filter((row) => row.cells[index].is_lowest)).toHaveLength(1)
    })
  })

  test('人工分组之后未匹配清单为空，换算之后目标货币是 USD', () => {
    expect(fixture<UnmatchedView>('unmatched').items).toHaveLength(1)
    expect(fixture<UnmatchedView>('unmatched-after').items).toHaveLength(0)
    expect(fixture<ProductsView>('products-after-conversion').target_currency).toBe('USD')
  })

  test('导出的 CSV：表头与固定响应一致，缺失金额是空字段', () => {
    const rows = fixtureText('export')
      .split(String.fromCharCode(10))
      .map((line) => line.trimEnd())

    expect(rows[0].startsWith('app_id,product_id,product_name,country_code,region_status,price_status,')).toBe(true)
    const unavailable = rows.find((row) => row.includes(',UNAVAILABLE,APP_UNAVAILABLE,'))
    expect(unavailable, '不可用地区的那一行').toBeDefined()
    expect(unavailable).not.toMatch(/,0(\.\d+)?,[A-Z]{3},/)
  })
})
