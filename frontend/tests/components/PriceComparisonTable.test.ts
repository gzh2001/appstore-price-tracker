import { describe, expect, test, vi } from 'vitest'

import PriceComparisonTable from '~/components/PriceComparisonTable.vue'
import type { ComparisonItem, ComparisonView, RegionView, StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const comparison = fixture<ComparisonView>('comparison')

/** 金额与货币代码之间的窄不断行空格。 */
const NARROW = ' '
const storefronts = fixture<StorefrontList>('storefronts').items
const regions = fixture<{ items: RegionView[] }>('regions-final').items

type State = {
  rows: ComparisonItem[]
  search: string
  filter: string
  order: 'asc' | 'desc'
  page: number
  pageSize: number
  localPrice: (item: ComparisonItem) => string
  percent: (value: string | null) => string
  detail: (item: ComparisonItem) => { label: string; value: string }[]
}

async function mountTable(items: ComparisonItem[] = comparison.items) {
  const copyText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined)
  const wrapper = await mountWithApi(PriceComparisonTable, installFakeApi({}), {
    props: { items, targetCurrency: comparison.target_currency, storefronts, regions, productName: 'Remove Ads', copyText },
  })
  const state = wrapper.vm as unknown as State
  return { wrapper, state, copyText, codes: () => state.rows.map((row) => row.country_code) }
}

function detailOf(state: State, code: string): Record<string, string> {
  const item = comparison.items.find((entry) => entry.country_code === code)
  if (!item) {
    throw new Error(`没有这个地区：${code}`)
  }
  return Object.fromEntries(state.detail(item).map((entry) => [entry.label, entry.value]))
}

describe('PriceComparisonTable 的排序', () => {
  test('有折算价的按价格升序在前，其余保持接口的先后排在末尾，一个都不删', async () => {
    const { codes } = await mountTable()

    expect(codes()).toEqual(['us', 'tr', 'cn', 'jp', 'gb', 'kr'])
  })

  test('降序时没有折算价的仍然在末尾', async () => {
    const { state, codes } = await mountTable()

    state.order = 'desc'
    await settle()

    expect(codes()).toEqual(['tr', 'us', 'cn', 'jp', 'gb', 'kr'])
  })

  test('排序按十进制比较，0.2 排在 0.199 后面', async () => {
    const items: ComparisonItem[] = [
      { ...comparison.items[0], country_code: 'aa', converted_price: '0.2', is_lowest: false },
      { ...comparison.items[0], country_code: 'bb', converted_price: '0.199', is_lowest: true },
      { ...comparison.items[0], country_code: 'cc', converted_price: '30', is_lowest: false },
      { ...comparison.items[0], country_code: 'dd', converted_price: '9.999', is_lowest: false },
    ]
    const { codes } = await mountTable(items)

    expect(codes()).toEqual(['bb', 'aa', 'dd', 'cc'])
  })
})

describe('PriceComparisonTable 的筛选', () => {
  test('仅有效价格、应用不可用、商品未展示、查询异常', async () => {
    const { state, codes } = await mountTable()

    state.filter = 'VALID'
    await settle()
    expect(codes()).toEqual(['us', 'tr'])

    state.filter = 'APP_UNAVAILABLE'
    await settle()
    expect(codes()).toEqual(['cn'])

    state.filter = 'NOT_LISTED'
    await settle()
    expect(codes()).toEqual(['jp'])

    state.filter = 'FAILED'
    await settle()
    expect(codes()).toEqual(['kr'])

    state.filter = 'all'
    await settle()
    expect(codes()).toHaveLength(6)
  })

  test('按地区搜索：中文名或代码', async () => {
    const { wrapper, state, codes } = await mountTable()

    state.search = '日本'
    await settle()
    expect(codes()).toEqual(['jp'])

    state.search = 'gb'
    await settle()
    expect(codes()).toEqual(['gb'])

    state.search = '亚特兰大'
    await settle()
    expect(codes()).toEqual([])
    expect(wrapper.text()).toContain('没有符合条件的地区')
  })

  test('筛选变化时通知页面，导出按同样的范围', async () => {
    const { wrapper, state } = await mountTable()

    state.filter = 'VALID'
    state.search = '美国'
    await settle()

    expect(wrapper.emitted('update:selection')?.at(-1)).toEqual([{ search: '美国', filter: 'VALID' }])
  })
})

describe('PriceComparisonTable 的内容', () => {
  test('每个地区的文字：名称、价格、货币、折算价、状态与来源', async () => {
    const text = (await mountTable()).wrapper.text()

    expect(text).toContain('美国 US')
    expect(text).toContain('Remove Ads')
    expect(text).toContain('$1.99')
    expect(text).toContain('USD')
    expect(text).toContain(`0.199${NARROW}CNY`)
    expect(text).toContain('— 应用未上架/不可用')
    expect(text).toContain('应用不可用')
    expect(text).toContain('商品未展示')
    expect(text).toContain('缺汇率')
    expect(text).toContain('查询异常')
    expect(text).toContain('名称') // 匹配方式
    expect(text).toContain('Apple 页面')
  })

  test('不可用地区在价格一栏里直接说明，差价是破折号（AC-35）', async () => {
    const { state } = await mountTable()
    const cn = comparison.items.find((item) => item.country_code === 'cn')!
    const us = comparison.items.find((item) => item.country_code === 'us')!

    expect(state.localPrice(cn)).toBe('— 应用未上架/不可用')
    expect(state.percent(cn.saving_vs_baseline_percent)).toBe('—')
    expect(state.percent(cn.above_min_percent)).toBe('—')
    expect(state.percent(us.above_min_percent)).toBe('0.00%')
  })

  test('展开行里有匹配依据、判定原因与提示', async () => {
    const { state } = await mountTable()
    const cn = detailOf(state, 'cn')
    const gb = detailOf(state, 'gb')

    expect(cn['标准名']).toBe('Remove Ads')
    expect(cn['匹配方式']).toBeUndefined() // 不可用地区没有匹配
    expect(gb['匹配方式']).toBe('名称')
    expect(cn['判定原因']).toBe('同一应用在本任务的其他地区返回 200')
    expect(cn['检查时间']).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/)
    expect(gb['提示']).toContain('缺汇率')
    expect(gb['本地金额']).toBe(`1.99${NARROW}GBP`)
    expect(detailOf(state, 'us')['汇率']).toBe('1 CNY = 10 USD')
  })

  test('复制折算价格', async () => {
    const { wrapper, copyText } = await mountTable()
    const button = wrapper.findAll('button.prices-table__copy')[0]

    await button.trigger('click')
    await settle()

    expect(copyText).toHaveBeenCalledWith('0.199')
    expect(wrapper.text()).toContain('已复制 0.199')
  })

  test('超过一页时分页，每页默认 20 条', async () => {
    const many: ComparisonItem[] = Array.from({ length: 45 }, (_, index) => ({
      ...comparison.items[0],
      country_code: `r${String(index).padStart(2, '0')}`,
      converted_price: String(index + 1),
      is_lowest: index === 0,
    }))
    const { wrapper, state } = await mountTable(many)

    expect(state.pageSize).toBe(20)
    expect(state.page).toBe(1)
    expect(wrapper.findAll('.el-table__body tr.el-table__row')).toHaveLength(20)

    await wrapper.find('.el-pagination .btn-next').trigger('click')
    await settle()

    expect(state.page).toBe(2)
  })
})

describe('PriceComparisonTable 在手机上', () => {
  const phoneScreen = () =>
    vi
      .spyOn(window, 'matchMedia')
      .mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() } as unknown as MediaQueryList)

  test('只留常用的列，折算价格紧跟地区；不可用的地区仍有说明（AC-35）', async () => {
    phoneScreen()
    try {
      const { wrapper } = await mountTable()
      const headers = wrapper.findAll('.el-table__header th').map((cell) => cell.text().trim())

      expect(headers.filter(Boolean)).toEqual(['地区', '折算价格', '本地价格', '数据状态', '商品名称', '来源'])
      expect(wrapper.text()).toContain('— 应用未上架/不可用')
    } finally {
      vi.restoreAllMocks()
    }
  })
})
