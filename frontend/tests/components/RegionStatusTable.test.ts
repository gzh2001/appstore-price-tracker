import { describe, expect, test } from 'vitest'

import RegionStatusTable from '~/components/RegionStatusTable.vue'
import type { RegionList, StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const regions = fixture<RegionList>('regions-final').items
const running = fixture<RegionList>('regions-running').items
const storefronts = fixture<StorefrontList>('storefronts').items

async function mountTable(items = regions) {
  const wrapper = await mountWithApi(RegionStatusTable, installFakeApi({}), {
    props: { regions: items, storefronts },
  })
  return wrapper
}

describe('RegionStatusTable', () => {
  test('每个地区一行：中文名、代码、状态文字与来源链接', async () => {
    const wrapper = await mountTable()
    const text = wrapper.text()

    expect(text).toContain('中国大陆')
    expect(text).toContain('CN')
    expect(text).toContain('应用未上架/不可用')
    expect(text).toContain('网络错误')
    expect(text).toContain('成功')
    expect(wrapper.findAll('a').map((link) => link.attributes('href'))).toContain(
      'https://apps.apple.com/cn/app/id6475594930?l=en'
    )
    const link = wrapper.findAll('a')[0]
    expect(link.attributes('target')).toBe('_blank')
    expect(link.attributes('rel')).toContain('noopener')
  })

  test('不可用地区说明判定原因；出错的地区给出可读的说明', async () => {
    const vm = wrapperVm(await mountTable())

    expect(vm.explain(regions.find((item) => item.country_code === 'cn')!)).toBe('同一应用在本任务的其他地区返回 200')
    expect(vm.explain(regions.find((item) => item.country_code === 'kr')!)).toBe('HTTP 500')
    expect(vm.explain(regions.find((item) => item.country_code === 'us')!)).toBe('—')
  })

  test('详情里有检查时间、原始链接与判定原因', async () => {
    const vm = wrapperVm(await mountTable())
    const detail = Object.fromEntries(
      vm.detail(regions.find((item) => item.country_code === 'cn')!).map((item: { label: string; value: string }) => [
        item.label,
        item.value,
      ])
    )

    expect(detail['判定原因']).toBe('同一应用在本任务的其他地区返回 200')
    expect(detail['证据']).toBe('同一任务里别的地区拿到了页面')
    expect(detail['HTTP 状态']).toBe('404')
    expect(detail['检查时间']).not.toBe('—')
    expect(detail['来源']).toBe('https://apps.apple.com/cn/app/id6475594930?l=en')
  })

  test('退避等待给出下次重试时间', async () => {
    const vm = wrapperVm(await mountTable())
    const row = {
      ...regions[0],
      status: 'RETRY_WAIT' as const,
      next_retry_at: '2026-11-24T12:00:05Z',
      attempts: 2,
      availability_reason: null,
    }

    expect(vm.explain(row)).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2} 重试（第 3 次）$/)
  })

  test('仅看失败', async () => {
    const wrapper = await mountTable()
    const checkbox = wrapper.find('input[type="checkbox"]')

    expect(wrapper.text()).toContain('中国大陆')
    await checkbox.setValue(true)
    await settle()

    const vm = wrapperVm(wrapper)
    expect(vm.shown.map((item: { country_code: string }) => item.country_code)).toEqual(['kr'])
    await checkbox.setValue(false)
    expect(vm.shown).toHaveLength(regions.length)
  })

  test('运行中的任务里抓取中的地区没有采集时间也不报错', async () => {
    const text = (await mountTable(running)).text()

    expect(text).toContain('抓取中')
  })

  test('空清单', async () => {
    expect((await mountTable([])).text()).toContain('还没有地区记录')
  })
})

function wrapperVm(wrapper: Awaited<ReturnType<typeof mountTable>>) {
  return wrapper.vm as unknown as {
    shown: { country_code: string }[]
    explain: (row: (typeof regions)[number]) => string
    detail: (row: (typeof regions)[number]) => { label: string; value: string }[]
  }
}
