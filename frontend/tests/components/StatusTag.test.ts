import { describe, expect, test } from 'vitest'

import StatusTag from '~/components/StatusTag.vue'
import { mountWithApi } from '../helpers/mount'
import { installFakeApi } from '../helpers/fakeApi'

async function tag(kind: 'region' | 'price' | 'task', status: string) {
  const wrapper = await mountWithApi(StatusTag, installFakeApi({}), { props: { kind, status } })
  return { text: wrapper.text(), classes: wrapper.find('.el-tag').classes() }
}

describe('StatusTag', () => {
  test('文字与状态一一对应，不能只靠颜色', async () => {
    expect((await tag('region', 'UNAVAILABLE')).text).toBe('应用未上架/不可用')
    expect((await tag('region', 'AVAILABILITY_UNKNOWN')).text).toBe('可用性待确认')
    expect((await tag('price', 'FX_UNAVAILABLE')).text).toBe('缺汇率')
    expect((await tag('price', 'FETCH_FAILED')).text).toBe('查询异常')
    expect((await tag('task', 'PARTIAL_SUCCESS')).text).toBe('部分成功')
  })

  test('色调只是补充', async () => {
    expect((await tag('region', 'SUCCESS')).classes).toContain('el-tag--success')
    expect((await tag('region', 'NETWORK_ERROR')).classes).toContain('el-tag--danger')
    expect((await tag('region', 'UNAVAILABLE')).classes).toContain('el-tag--info')
    expect((await tag('price', 'FX_UNAVAILABLE')).classes).toContain('el-tag--warning')
  })

  test('认不出的状态原样显示', async () => {
    expect((await tag('task', 'SOMETHING_NEW')).text).toBe('SOMETHING_NEW')
  })
})
