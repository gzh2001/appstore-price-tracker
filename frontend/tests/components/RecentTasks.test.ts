import { describe, expect, test } from 'vitest'

import RecentTasks from '~/components/RecentTasks.vue'
import type { AppView, TaskView } from '~/types/api'
import { useTasksStore } from '~/stores/tasks'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type Handler } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const finished = fixture<TaskView>('task-finished')
const running = fixture<TaskView>('task-running')
const app = fixture<AppView>('app')

async function mountRecent(routes: Record<string, Handler> = {}) {
  const fake = installFakeApi({
    'GET /tasks/:id': (_call, params) => ({ ...finished, task_id: params.id }),
    'GET /apps/:id': () => app,
    ...routes,
  })
  const wrapper = await mountWithApi(RecentTasks, fake)
  return { wrapper, fake }
}

async function settleDeep(): Promise<void> {
  // 详情、应用名称两轮请求
  await settle()
  await settle()
}

describe('RecentTasks', () => {
  test('没有记录时是空态', async () => {
    const { wrapper } = await mountRecent()

    expect(wrapper.text()).toContain('还没有查询记录')
  })

  test('列出最近的任务，点击进入已有的结果', async () => {
    const { wrapper } = await mountRecent()
    const tasks = useTasksStore()
    tasks.remember('task_a')
    tasks.remember('task_b')
    await settleDeep()

    expect(wrapper.text()).toContain('Juno: New Origins')
    expect(wrapper.text()).toContain('部分成功')
    expect(wrapper.findAll('a').map((link) => link.attributes('href'))).toEqual([
      '/tasks/task_b/results',
      '/tasks/task_a/results',
    ])
  })

  test('还没结束的任务进进度页', async () => {
    const { wrapper } = await mountRecent({
      'GET /tasks/:id': (_call, params) => ({ ...running, task_id: params.id }),
    })
    useTasksStore().remember('task_running')
    await settleDeep()

    expect(wrapper.text()).toContain('运行中')
    expect(wrapper.find('a').attributes('href')).toBe('/tasks/task_running')
  })

  test('服务端已经没有的任务从记录里去掉', async () => {
    const { wrapper } = await mountRecent({
      'GET /tasks/:id': (_call, params) =>
        params.id === 'task_gone' ? envelope(404, 'TASK_NOT_FOUND', '任务 task_gone 不存在') : { ...finished, task_id: params.id },
    })
    const tasks = useTasksStore()
    tasks.remember('task_kept')
    tasks.remember('task_gone')
    await settleDeep()

    expect(tasks.recentIds).toEqual(['task_kept'])
    expect(wrapper.text()).not.toContain('task_gone')
  })

  test('应用名称取不到时显示 App ID', async () => {
    const { wrapper } = await mountRecent({ 'GET /apps/:id': () => envelope(404, 'APP_NOT_FOUND', '还没有被查询过') })
    useTasksStore().remember('task_x')
    await settleDeep()

    expect(wrapper.text()).toContain('6475594930')
  })
})
