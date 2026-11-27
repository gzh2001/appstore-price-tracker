import { describe, expect, test } from 'vitest'

import UnmatchedProducts from '~/components/UnmatchedProducts.vue'
import type { MappingGroup, ProductView, RegionView, StorefrontList, UnmatchedItemView } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const items = fixture<{ items: UnmatchedItemView[] }>('unmatched').items
const products = fixture<{ products: ProductView[] }>('products').products
const regions = fixture<{ items: RegionView[] }>('regions-final').items
const storefronts = fixture<StorefrontList>('storefronts').items
const mappingsAfter = fixture<{ groups: MappingGroup[] }>('mappings-after').groups

async function mountView(overrides: Record<string, unknown> = {}) {
  const wrapper = await mountWithApi(UnmatchedProducts, installFakeApi({}), {
    props: { items, products, regions, mappings: [], appId: '6475594930', storefronts, busy: null, ...overrides },
  })
  await settle()
  return wrapper
}

describe('UnmatchedProducts', () => {
  test('未匹配商品：原始名称、地区、价格、原因与候选', async () => {
    const withCandidate = [{ ...items[0], candidates: [{ id: 'prod_1', key: 'name:remove ads', name: 'Remove Ads', match_method: 'NORMALIZED_NAME' }] }]
    const text = (await mountView({ items: withCandidate })).text()

    expect(text).toContain('1 项')
    expect(text).toContain('日本 JP')
    expect(text).toContain('広告削除') // 页面原文
    expect(text).toContain('¥300')
    expect(text).toContain('JPY')
    expect(text).toContain('没有其他地区的同名条目')
    expect(text).toContain('Remove Ads') // 候选标准商品
    expect(text).toContain('不进入比价')
  })

  test('没有候选时是破折号', async () => {
    expect((await mountView()).text()).toContain('—')
  })

  test('没有未匹配的商品', async () => {
    expect((await mountView({ items: [] })).text()).toContain('没有未匹配的商品')
  })

  test('异常地区列表与重试、重新检查的入口', async () => {
    const wrapper = await mountView()
    const text = wrapper.text()

    expect(text).toContain('异常地区')
    expect(text).toContain('韩国 KR')
    expect(text).toContain('网络错误')
    expect(text).toContain('HTTP_500')
    expect(text).not.toContain('中国大陆 CN 应用未上架/不可用') // 不可用不是异常地区

    const retry = wrapper.findAll('button').find((button) => button.text() === '重试失败地区')
    const recheck = wrapper.findAll('button').find((button) => button.text() === '重新检查不可用地区')
    expect(retry).toBeDefined()
    expect(recheck).toBeDefined()
    await retry!.trigger('click')
    await recheck!.trigger('click')

    expect(wrapper.emitted('retry')).toHaveLength(1)
    expect(wrapper.emitted('recheck')).toHaveLength(1)
  })

  test('每个地区都正常时没有重试入口', async () => {
    const ok = regions.map((item) => ({ ...item, status: 'SUCCESS' as const, retryable: false }))

    const text = (await mountView({ regions: ok })).text()

    expect(text).toContain('每个地区都拿到了页面')
    expect(text).not.toContain('重试失败地区')
  })

  test('已有的人工分组列出来', async () => {
    const text = (await mountView({ mappings: mappingsAfter })).text()

    expect(text).toContain('已有的人工分组')
    expect(text).toContain('Remove Ads')
    expect(text).toContain('日本 JP「広告削除」')
  })

  test('选中条目后可以归组，保存后通知页面', async () => {
    const wrapper = await mountView()
    const state = wrapper.vm as unknown as {
      selected: UnmatchedItemView[]
      onSelection: (rows: UnmatchedItemView[]) => void
      onSaved: (view: { app_id: string; version: number; groups: unknown[] }) => void
    }
    const button = () => wrapper.findAll('button').find((item) => item.text().includes('归组'))!

    expect(button().attributes('disabled')).toBeDefined()

    state.onSelection(items)
    await settle()

    expect(button().text()).toBe('把选中的 1 项归组')
    await button().trigger('click')
    await settle()

    expect(document.querySelector('.el-dialog')?.textContent).toContain('広告削除')

    state.onSaved({ app_id: '6475594930', version: 1, groups: [] })
    await settle()

    expect(wrapper.emitted('grouped')).toHaveLength(1)
    expect(state.selected).toEqual([]) // 归组完成后清掉选择
  })
})
