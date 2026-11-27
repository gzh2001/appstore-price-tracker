import { describe, expect, test } from 'vitest'

import StorefrontSelector from '~/components/StorefrontSelector.vue'
import type { StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi } from '../helpers/mount'

const storefronts = fixture<StorefrontList>('storefronts').items
const codes = storefronts.filter((item) => item.enabled).map((item) => item.country_code)

async function mountSelector(modelValue: string[] = []) {
  const wrapper = await mountWithApi(StorefrontSelector, installFakeApi({}), {
    props: { storefronts, modelValue },
  })
  return wrapper
}

function button(wrapper: Awaited<ReturnType<typeof mountSelector>>, label: string) {
  const found = wrapper.findAll('button').find((item) => item.text() === label)
  if (!found) {
    throw new Error(`没有找到按钮：${label}`)
  }
  return found
}

describe('StorefrontSelector', () => {
  test('按地区组分组，只列启用的地区', async () => {
    const wrapper = await mountSelector()
    const groups = wrapper.vm.groups as { label: string; items: { country_code: string }[] }[]

    // 分组按清单里的先后出现：au 是亚太，br 是美洲，de 是欧洲
    expect(groups.map((group) => group.label)).toEqual(['亚太地区', '美洲', '欧洲'])
    expect(groups.flatMap((group) => group.items.map((item) => item.country_code)).sort()).toEqual([...codes].sort())
  })

  test('按中文名、英文名或代码搜索', async () => {
    const wrapper = await mountSelector()
    const shown = (keyword: string) => {
      wrapper.vm.filter(keyword)
      return (wrapper.vm.groups as { items: { country_code: string }[] }[]).flatMap((group) =>
        group.items.map((item) => item.country_code)
      )
    }

    expect(shown('日本')).toEqual(['jp'])
    expect(shown('japan')).toEqual(['jp'])
    expect(shown('  JP ')).toEqual(['jp'])
    expect(shown('united')).toEqual(['gb', 'us']) // 英文名里带 United 的有两个
    expect(shown('').sort()).toEqual([...codes].sort())
    expect(shown('亚特兰大')).toEqual([])
  })

  test('显示已选数量', async () => {
    const wrapper = await mountSelector(['us', 'jp'])

    expect(wrapper.text()).toContain('已选 2 个地区')
  })

  test('全选与清空', async () => {
    const wrapper = await mountSelector(['us'])

    await button(wrapper, '全选').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([codes])

    await button(wrapper, '清空').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([[]])
  })
})
