import { describe, expect, test } from 'vitest'

import ExchangeRateInfo from '~/components/ExchangeRateInfo.vue'
import type { ComparisonView, ExchangeRatesView, ExchangeView } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi } from '../helpers/mount'

const rates = fixture<ExchangeRatesView>('exchange-rates')
const overview = fixture<ComparisonView>('comparison').exchange

async function show(exchange: ExchangeView | null, rates: ExchangeRatesView | null): Promise<string> {
  const wrapper = await mountWithApi(ExchangeRateInfo, installFakeApi({}), {
    props: { exchange, rates },
  })
  return wrapper.text()
}

describe('ExchangeRateInfo', () => {
  test('汇率来源、获取时间与各币种的实际日期', async () => {
    const text = await show(overview, rates)

    expect(text).toContain('汇率来源 fake')
    expect(text).toContain('1 CNY 等于若干该货币')
    for (const rate of rates.rates) {
      expect(text).toContain(rate.currency)
      if (rate.rate_date) {
        expect(text).toContain(rate.rate_date)
      }
    }
    expect(text).toContain('标价不等于实际支付成本')
  })

  test('没有汇率的币种带出原因', async () => {
    expect(await show(overview, rates)).toContain('没有汇率：提供方没有返回该货币的汇率')
  })

  test('汇率过期与日期不一致都有文字提示（AC-23）', async () => {
    const stale = await show({ ...overview, stale: true, mixed_rate_dates: true }, null)

    expect(stale).toContain('部分汇率已过期，折算价格仅供参考')
    expect(stale).toContain('各币种的汇率日期不一致')
  })

  test('汇率获取失败时说明', async () => {
    const text = await show({ ...overview, error: '汇率提供方发生错误：ConnectError' }, null)

    expect(text).toContain('汇率获取失败：汇率提供方发生错误：ConnectError')
  })

  test('明细取不到时只显示概况', async () => {
    const text = await show(overview, null)

    expect(text).toContain('汇率信息')
    expect(text).not.toContain('GBP')
  })
})
