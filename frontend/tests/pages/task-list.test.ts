/**
 * 任务列表页：分页、状态文字与进入任务。
 */

import { defineComponent, h } from 'vue'
import { describe, expect, test } from 'vitest'

import type { TaskPage, TaskView } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type Handler } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

import TaskList from '~/pages/tasks/index.vue'

const PAGE = defineComponent({ setup: () => () => h(TaskList) })

const listed = fixture<TaskPage>('task-list')
const sample = fixture<TaskView>('task-finished')

function pageOf(total: number, page = 1): TaskPage {
  const items = Array.from({ length: Math.min(total - (page - 1) * 20, 20) }, (_, index) => ({
    ...sample,
    task_id: `task_p${page}_${index}`,
    status: index % 2 ? ('QUEUED' as const) : ('PARTIAL_SUCCESS' as const),
    result_available: index % 2 === 0,
  }))
  return { items, total, page, page_size: 20 }
}

async function open(routes: Record<string, Handler> = {}, path = '/tasks') {
  const fake = installFakeApi({ 'GET /tasks': (call) => pageOf(listed.total, Number(call.query.page ?? 1)), ...routes })
  const wrapper = await mountWithApi(PAGE, fake, { route: path })
  await settle()
  return { wrapper, fake }
}

describe('任务列表页', () => {
  test('列出任务：应用、地区数、状态与进入任务的链接', async () => {
    const { wrapper } = await open()

    expect(wrapper.text()).toContain('6475594930')
    expect(wrapper.text()).toContain('部分成功')
    expect(wrapper.find('a').attributes('href')).toBe('/tasks/task_p1_0/results') // 已有结果的进结果页
    expect(wrapper.findAll('a')[1].attributes('href')).toBe('/tasks/task_p1_1') // 没结束的进进度页
  })

  test('超过一页时能翻页', async () => {
    const { wrapper, fake } = await open({ 'GET /tasks': (call) => pageOf(45, Number(call.query.page ?? 1)) })

    expect(wrapper.text()).toContain('45')
    expect(fake.last('GET', '/tasks')?.query).toMatchObject({ page: '1', page_size: '20' })

    const next = wrapper.find('.el-pagination .btn-next')
    await next.trigger('click')
    await settle()
    await settle()

    expect(fake.last('GET', '/tasks')?.query).toMatchObject({ page: '2', page_size: '20' })
  })

  test('按地址里的页码打开', async () => {
    const { fake } = await open({ 'GET /tasks': (call) => pageOf(45, Number(call.query.page ?? 1)) }, '/tasks?page=3')

    expect(fake.last('GET', '/tasks')?.query).toMatchObject({ page: '3' })
  })

  test('一个任务都没有', async () => {
    const { wrapper } = await open({ 'GET /tasks': () => pageOf(0) })

    expect(wrapper.text()).toContain('还没有查询任务')
  })

  test('取不到列表：提示与重试入口', async () => {
    let fail = true
    const { wrapper, fake } = await open({
      'GET /tasks': () => (fail ? envelope(500, 'INTERNAL_ERROR', '服务内部错误') : pageOf(listed.total)),
    })

    expect(wrapper.text()).toContain('任务列表取不到')
    expect(wrapper.text()).toContain('服务内部错误')

    fail = false
    const retry = wrapper.findAll('button').find((button) => button.text() === '重试')
    await retry!.trigger('click')
    await settle()

    expect(fake.calls.filter((call) => call.path === '/tasks')).toHaveLength(2)
    expect(wrapper.text()).not.toContain('任务列表取不到')
  })
})
