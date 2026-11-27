/**
 * 手动分组的对话框：带上已有分组保存、并入已有商品、被拒绝时保留选择。
 */

import { describe, expect, test } from 'vitest'

import ManualGroupDialog from '~/components/ManualGroupDialog.vue'
import type { MappingsView, ProductView, StorefrontList, UnmatchedItemView } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const unmatched = fixture<{ items: UnmatchedItemView[] }>('unmatched')
const products = fixture<{ products: ProductView[] }>('products').products
const storefronts = fixture<StorefrontList>('storefronts').items
const mappingsAfter = fixture<MappingsView>('mappings-after')
const APP_ID = '6475594930'
const REMOVE_ADS = 'name:remove ads'

type State = { save: () => Promise<void>; valid: boolean; mode: 'new' | 'existing'; name: string; target: string }

function element(selector: string): HTMLElement {
  const found = document.querySelector(selector)
  if (!found) {
    throw new Error(`对话框里没有：${selector}`)
  }
  return found as HTMLElement
}

function saveButton(): HTMLButtonElement {
  const found = [...document.querySelectorAll<HTMLButtonElement>('.el-dialog__footer button')].find((button) =>
    button.textContent?.includes('保存并重新归并')
  )
  if (!found) {
    throw new Error('没有保存按钮')
  }
  return found
}

async function openDialog(existing: MappingsView['groups'] = [], refuse = false) {
  const fake = installFakeApi({
    'PUT /apps/:id/mappings': () =>
      refuse
        ? envelope(422, 'MAPPING_INVALID', '条目（jp，広告削除）已经属于另一个人工分组')
        : mappingsAfter,
  })
  const wrapper = await mountWithApi(ManualGroupDialog, fake, {
    props: { modelValue: true, items: unmatched.items, products, mappings: existing, appId: APP_ID, storefronts },
  })
  await settle()
  await settle()
  const state = wrapper.vm as unknown as State
  return { wrapper, fake, state }
}

describe('ManualGroupDialog', () => {
  test('列出选中的条目；名称没填时不能保存', async () => {
    const { state } = await openDialog()

    expect(element('.el-dialog').textContent).toContain('把选中的 1 个商品归到一起')
    expect(element('.el-dialog').textContent).toContain('広告削除')
    expect(element('.el-dialog').textContent).toContain('¥300')
    expect(saveButton().disabled).toBe(true)
    expect(state.valid).toBe(false)
  })

  test('归为新商品：保存后通知页面重新归并', async () => {
    const { wrapper, fake, state } = await openDialog()

    state.name = '去广告'
    await settle()
    expect(state.valid).toBe(true)
    saveButton().click()
    await settle()
    await settle()

    expect(fake.last('PUT')).toMatchObject({
      path: `/apps/${APP_ID}/mappings`,
      body: { groups: [{ members: [{ region: 'jp', name: '広告削除' }], label: '去广告' }] },
    })
    expect(wrapper.emitted('update:modelValue')).toContainEqual([false])
    expect(wrapper.emitted('saved')?.[0]?.[0]).toMatchObject({ version: 1 })
  })

  test('保存时带上已有的人工分组（接口是整体替换）', async () => {
    const { fake, state } = await openDialog(mappingsAfter.groups)

    state.name = '另一个分组'
    await settle()
    saveButton().click()
    await settle()
    await settle()

    const body = fake.last('PUT')?.body as { groups: unknown[] }
    expect(body.groups).toHaveLength(2)
    expect(body.groups[0]).toEqual({
      members: [{ region: 'jp', name: '広告削除' }],
      label: null,
      target: REMOVE_ADS,
    })
    expect(body.groups[1]).toMatchObject({ label: '另一个分组' })
  })

  test('并入已有商品', async () => {
    const { fake, state } = await openDialog()

    state.mode = 'existing'
    state.target = REMOVE_ADS
    await settle()
    expect(state.valid).toBe(true)
    saveButton().click()
    await settle()
    await settle()

    expect((fake.last('PUT')?.body as { groups: { target?: string }[] }).groups[0].target).toBe(REMOVE_ADS)
  })

  test('“目标商品”的下拉框有自己的可访问名称', async () => {
    const { state } = await openDialog()

    state.mode = 'existing' // 选了“并入已有商品”才渲染这个下拉框
    await settle()
    const label = [...document.querySelectorAll<HTMLLabelElement>('.el-dialog label')].find(
      (element) => element.textContent?.trim() === '目标商品'
    )
    expect(label?.htmlFor, 'label 要通过 for 关联到输入框').not.toBe('')
    expect(document.getElementById(label?.htmlFor ?? '')?.getAttribute('role')).toBe('combobox')
  })

  test('没有可并入的商品时只能新建', async () => {
    await mountWithApi(ManualGroupDialog, installFakeApi({}), {
      props: { modelValue: true, items: unmatched.items, products: [], mappings: [], appId: APP_ID, storefronts },
    })
    await settle()
    await settle()

    const existing = [...document.querySelectorAll<HTMLInputElement>('.el-dialog input[type="radio"]')].find(
      (radio) => radio.value === 'existing'
    )
    expect(existing?.disabled).toBe(true)
  })

  test('被服务端拒绝：对话框不关，显示原因（AC-24）', async () => {
    const { wrapper, fake, state } = await openDialog([], true)

    state.name = '去广告'
    await settle()
    saveButton().click()
    await settle()
    await settle()

    expect(fake.calls.filter((call) => call.method === 'PUT')).toHaveLength(1)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.emitted('saved')).toBeUndefined()
    expect(element('.el-dialog [role="alert"]').textContent).toContain('条目（jp，広告削除）已经属于另一个人工分组')
    expect(state.name).toBe('去广告') // 用户填的内容还在
    expect(element('.el-dialog').textContent).toContain('広告削除') // 选中的条目还在
  })
})
