import { describe, expect, test } from 'vitest'

import AppSummary from '~/components/AppSummary.vue'
import type { AppView, RegionView, TaskView } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi } from '../helpers/mount'

const finished = fixture<TaskView>('task-finished')
const app = fixture<AppView>('app')
const regions = fixture<{ items: RegionView[] }>('regions-final').items

async function mountSummary(overrides: Record<string, unknown> = {}) {
  const wrapper = await mountWithApi(AppSummary, installFakeApi({}), {
    props: { task: finished, app, regions, validCount: 2, abnormalCount: 4, targetCurrency: 'CNY', collectedAt: ['2026-11-24T12:00:01.274026Z'], ...overrides },
  })
  return wrapper
}

describe('AppSummary', () => {
  test('应用头部：名称、App ID、采集时间范围、地区覆盖与原始页面', async () => {
    const text = (await mountSummary()).text()

    expect(text).toContain('Juno: New Origins')
    expect(text).toContain('6475594930')
    expect(text).toContain('公开内购标价')
    expect(text).toContain('有效比价 2 / 请求 6')
    expect(text).toContain('查看异常地区（4）')
    expect(text).toContain('在 App Store 查看')
    expect(text).toContain('目标货币')
    expect(text).toContain('CNY')
    expect(text).toContain('标价不等于实际支付成本')
  })

  test('没有应用名称时用 App ID 代替', async () => {
    const text = (await mountSummary({ app: null })).text()

    expect(text).toContain('App 6475594930')
  })

  test('没有异常地区时不出入口', async () => {
    const wrapper = await mountSummary({ abnormalCount: 0 })

    expect(wrapper.text()).not.toContain('查看异常地区')
    expect(wrapper.text()).not.toContain('没有有效价格')
  })

  test('缓存命中独立说明', async () => {
    const cached = regions.map((item) => ({ ...item, cache_hit: item.country_code === 'us' }))

    expect((await mountSummary({ regions: cached })).text()).toContain('其中 1 个地区的价格来自缓存')
  })

  test('原始页面链接指向 Apple，新标签页打开', async () => {
    const link = (await mountSummary()).find('a')

    expect(link.attributes('href')).toMatch(/^https:\/\/apps\.apple\.com\/[a-z]{2}\/app\/id6475594930/)
    expect(link.attributes('target')).toBe('_blank')
    expect(link.attributes('rel')).toContain('noopener')
  })

  test('刷新价格与导出', async () => {
    const wrapper = await mountSummary()

    const refresh = wrapper.findAll('button').find((button) => button.text() === '刷新价格')
    await refresh!.trigger('click')
    expect(wrapper.emitted('refresh')).toHaveLength(1)

    // 下拉菜单的真实交互由端到端测试覆盖；这里只看选了导出格式之后发生什么
    ;(wrapper.vm as unknown as { exportAs: (format: 'csv' | 'json') => void }).exportAs('csv')
    expect(wrapper.emitted('export')).toEqual([['csv']])
  })
})
