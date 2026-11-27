import { describe, expect, test } from 'vitest'

import PriceSummary from '~/components/PriceSummary.vue'
import type { ComparisonView, StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi } from '../helpers/mount'

const comparison = fixture<ComparisonView>('comparison')
const baselineUs = fixture<ComparisonView>('comparison-baseline-us')
const baselineTr = fixture<ComparisonView>('comparison-baseline-tr')
const baselineCn = fixture<ComparisonView>('comparison-baseline-cn')
const storefronts = fixture<StorefrontList>('storefronts').items

async function cards(view: ComparisonView = comparison) {
  const wrapper = await mountWithApi(PriceSummary, installFakeApi({}), {
    props: { summary: view.summary, items: view.items, targetCurrency: view.target_currency, storefronts },
  })
  const text = wrapper.text()
  const card = (label: string) => {
    const start = text.indexOf(label)
    if (start < 0) {
      throw new Error(`没有这张卡片：${label}`)
    }
    return text.slice(start, start + 60)
  }
  return { wrapper, text, card }
}

describe('PriceSummary', () => {
  test('最低、最高与价差都直接用接口给的金额', async () => {
    const { card } = await cards()

    expect(card('最低折算价格')).toContain('0.199')
    expect(card('最低折算价格')).toContain('美国 US')
    expect(card('最高折算价格')).toContain('9.999')
    expect(card('最高折算价格')).toContain('土耳其 TR')
    expect(card('价差')).toContain('9.800')
  })

  test('没有有效价格时整块不显示（全部不可用时不留空的最低价卡片）', async () => {
    const { wrapper } = await cards({ ...comparison, summary: { ...comparison.summary, min_price: null, max_price: null, spread: null } })

    expect(wrapper.find('section').exists()).toBe(false)
  })

  test('并列最低价全部列出', async () => {
    const { card, text } = await cards({
      ...comparison,
      summary: { ...comparison.summary, min_price: '0.199', min_regions: ['tr', 'us'] },
    })

    const lowest = card('最低折算价格')
    expect(lowest).toContain('美国 US')
    expect(lowest).toContain('土耳其 TR')
    expect(text).toContain('并列最低价')
  })

  test('没选基准地区时如实说明', async () => {
    const { card } = await cards()

    expect(card('相较基准地区')).toContain('未选择基准地区')
  })

  test('基准地区不可用：说明原因，不换成别的地区（AC-35）', async () => {
    const { card } = await cards(baselineCn)

    const card_ = card('相较基准地区')
    expect(card_).toContain('基准地区不可用，无法计算差价')
    expect(card_).not.toContain('便宜')
  })

  test('最低价地区比基准地区便宜', async () => {
    const { card } = await cards(baselineTr)

    expect(card('相较基准地区')).toContain('便宜 98.01%')
    expect(card('相较基准地区')).toContain('土耳其 TR')
  })

  test('最低价地区就是基准地区', async () => {
    const { card } = await cards(baselineUs)

    expect(card('相较基准地区')).toContain('相同')
  })

  test('只有一个有效地区时不可比较', async () => {
    const only = { ...comparison, items: comparison.items.filter((item) => item.country_code === 'us') }
    const { card } = await cards(only)

    expect(card('相较基准地区')).toContain('不可比较')
  })
})
