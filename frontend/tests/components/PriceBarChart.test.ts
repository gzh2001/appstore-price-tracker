/**
 * 价格柱状图。图表库本身不测（它自己有测试），这里只看我们交给它的数据：
 * 谁进了图、先后次序、标了什么、缺失的价格有没有被画成零。
 */

import { describe, expect, test, vi } from 'vitest'

import type { ComparisonItem, ComparisonView, StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const chart = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn(), clear: vi.fn() }

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  init: vi.fn(() => chart),
}))

import PriceBarChart from '~/components/PriceBarChart.vue'

const comparison = fixture<ComparisonView>('comparison')
const storefronts = fixture<StorefrontList>('storefronts').items

interface Option {
  yAxis: { data: string[] }
  series: { data: { value: number; itemStyle: { color: string } }[] }[]
}

function lastOption(): Option {
  return chart.setOption.mock.calls.at(-1)?.[0] as Option
}

async function mountChart(items: ComparisonItem[]) {
  return mountWithApi(PriceBarChart, installFakeApi({}), {
    props: { items, targetCurrency: comparison.target_currency, storefronts },
  })
}

function manyValid(count: number): ComparisonItem[] {
  return Array.from({ length: count }, (_, index) => ({
    ...comparison.items[0],
    country_code: `r${String(index).padStart(2, '0')}`,
    converted_price: String(count - index),
    is_lowest: index === count - 1,
  }))
}

describe('PriceBarChart', () => {
  test('只有有折算价的地区进图，最低的在最上面并标出来', async () => {
    const wrapper = await mountChart(comparison.items)

    const option = lastOption()
    expect(option.yAxis.data).toEqual(['美国 US（最低）', '土耳其 TR'])
    expect(option.series[0].data.map((point) => point.value)).toEqual([0.199, 9.999])
    expect(option.series[0].data[0].itemStyle.color).toBe('#15803d') // 最低价绿色，另有文字标识
    expect(wrapper.text()).toContain('展示 2 / 共 2 个有效地区')
    expect(wrapper.text()).toContain('没有折算价的地区不绘制')
  })

  test('默认只展示最低的前 15 个，可以切换全部', async () => {
    const wrapper = await mountChart(manyValid(25))

    expect(lastOption().yAxis.data).toHaveLength(15)
    expect(lastOption().yAxis.data[0]).toMatch(/^r24 R24（最低）$/)
    expect(wrapper.text()).toContain('展示 15 / 共 25 个有效地区')

    await wrapper.find('input[type="checkbox"]').setValue(true)
    await settle()

    expect(lastOption().yAxis.data).toHaveLength(25)
    expect(wrapper.text()).toContain('展示 25 / 共 25 个有效地区')
  })

  test('不足 15 个时不出切换开关', async () => {
    const wrapper = await mountChart(manyValid(10))

    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
    expect(lastOption().yAxis.data).toHaveLength(10)
  })

  test('一个有折算价的地区都没有时清空图，不画成零', async () => {
    await mountChart(comparison.items.filter((item) => item.price_status !== 'VALID'))

    expect(chart.clear).toHaveBeenCalled()
  })

  test('无障碍说明：价格最低的有效地区是谁', async () => {
    const wrapper = await mountChart(comparison.items)

    expect(wrapper.find('[role="img"]').attributes('aria-label')).toBe('价格最低的有效地区是美国 US（最低）')
  })
})
