/**
 * 任务进度页：按地址恢复任务、轮询、操作按钮与被拒绝时的提示。
 */

import { defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { ElMessageBox } from 'element-plus'
// 页面里的 navigateTo 是自动引入的，实际来自这个模块
import { navigateTo } from '#app/composables/router'

import type { RegionList, TaskView } from '~/types/api'
import { useTasksStore } from '~/stores/tasks'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type FakeApi, type Handler } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

vi.mock('#app/composables/router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('#app/composables/router')>()),
  navigateTo: vi.fn(),
}))

vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessageBox: { confirm: vi.fn().mockResolvedValue('confirm') },
}))

import TaskPage from '~/pages/tasks/[taskId]/index.vue'

const running = fixture<TaskView>('task-running')
const finished = fixture<TaskView>('task-finished')
const unavailable = fixture<TaskView>('task-unavailable')
const regions = fixture<RegionList>('regions-final').items
const regionsUnavailable = fixture<RegionList>('regions-unavailable').items
const retried = fixture<TaskView>('retry')

const PAGE = defineComponent({ setup: () => () => h(TaskPage) })

async function openPage(routes: Record<string, Handler> = {}, path = '/tasks/task_abc') {
  const fake = installFakeApi({
    'GET /tasks/:id': () => finished,
    'GET /tasks/:id/regions': () => ({ task_id: 'task_abc', items: regions }),
    'GET /apps/:id': () => fixture('app'),
    'GET /storefronts': () => fixture('storefronts'),
    'GET /currencies': () => fixture('currencies'),
    'POST /tasks/:id/cancel': () => ({ ...running, status: 'CANCELLED' }),
    'POST /tasks/:id/retry': () => retried,
    'POST /tasks/:id/recheck': () => fixture('recheck'),
    ...routes,
  })
  const wrapper = await mountWithApi(PAGE, fake, { route: path })
  await settle()
  await settle()
  const vm = wrapper.findComponent(TaskPage).vm as unknown as {
    cancel: () => Promise<void>
    retry: () => Promise<void>
    recheck: () => Promise<void>
  }
  return { wrapper, fake, vm }
}

beforeEach(() => {
  vi.mocked(navigateTo).mockReset()
  vi.mocked(navigateTo).mockResolvedValue(undefined as never)
  vi.mocked(ElMessageBox.confirm).mockClear()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('任务进度页', () => {
  test('任务不存在：提示并给出返回入口', async () => {
    const { wrapper } = await openPage({
      'GET /tasks/:id': () => envelope(404, 'TASK_NOT_FOUND', '任务 task_abc 不存在'),
    })

    expect(wrapper.text()).toContain('任务不存在')
    expect(wrapper.text()).toContain('任务 task_abc 不存在（请求标识 req_fake）')
    expect(wrapper.find('a').attributes('href')).toBe('/')
  })

  test('按地址里的任务恢复，刷新不丢（AC-17）', async () => {
    const { wrapper, fake } = await openPage({}, '/tasks/task_abc')

    expect(fake.calls.filter((call) => call.path === '/tasks/task_abc').length).toBeGreaterThan(0)
    expect(wrapper.text()).toContain('6 / 6 个地区已完成')
    expect(useTasksStore().recentIds).toContain('task_abc')
    expect(wrapper.text()).toContain('Juno: New Origins')
  })

  test('未结束的任务开始轮询，终态后停止', async () => {
    vi.useFakeTimers()
    let calls = 0
    const { wrapper } = await openPage({
      'GET /tasks/:id': () => (++calls === 1 ? running : finished),
    })
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)

    expect(wrapper.text()).toContain('3 / 6 个地区已完成')
    expect(wrapper.text()).toContain('正在抓取地区价格')
    await vi.advanceTimersByTimeAsync(2000)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.text()).toContain('6 / 6 个地区已完成')
    const before = calls
    await vi.advanceTimersByTimeAsync(20000)
    expect(calls).toBe(before) // 进入终态后不再查询
  })

  test('轮询出错时页面说明会自动重试', async () => {
    vi.useFakeTimers()
    let calls = 0
    const { wrapper } = await openPage({
      'GET /tasks/:id': () => {
        calls += 1
        if (calls === 2) {
          return envelope(503, 'NOT_READY', '服务还在启动，暂时不能接受任务')
        }
        return running
      },
    })
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(4000) // 失败后间隔加倍：2 秒 → 4 秒
    await vi.advanceTimersByTimeAsync(0)

    expect(wrapper.text()).toContain('进度暂时取不到')
    expect(wrapper.text()).toContain('服务还在启动，暂时不能接受任务')
  })

  test('结束后：有可重试地区与不可用地区时给出对应操作', async () => {
    const { wrapper } = await openPage()
    const buttons = wrapper.findAll('button').map((button) => button.text())
    const text = wrapper.text()

    expect(buttons).toContain('重试失败地区')
    expect(buttons).toContain('重新检查不可用地区')
    expect(buttons).not.toContain('取消剩余任务')
    expect(wrapper.find('a.el-button').attributes('href')).toBe('/tasks/task_abc/results')
    expect(text).toContain('查看已有结果')
    expect(text).not.toContain('临时视图')
    expect(text).toContain('中国大陆')
    expect(text).toContain('应用未上架/不可用')
  })

  test('只有确认不可用的地区：没有普通重试，有重新检查，仍能进入结果页', async () => {
    const { wrapper } = await openPage({
      'GET /tasks/:id': () => unavailable,
      'GET /tasks/:id/regions': () => ({ task_id: 'task_abc', items: regionsUnavailable }),
    })
    const buttons = wrapper.findAll('button').map((button) => button.text())

    expect(buttons).not.toContain('重试失败地区')
    expect(buttons).toContain('重新检查不可用地区')
    expect(wrapper.text()).toContain('所选地区都确认不可用，没有有效价格')
    expect(wrapper.text()).toContain('中国大陆')
    // 接口说没有可比的结果，但结果页保留着地区清单与原因（AC-32），要能走到那里
    expect(wrapper.find('a.el-button').text()).toBe('查看地区结果')
    expect(wrapper.find('a.el-button').attributes('href')).toBe('/tasks/task_abc/results')
  })

  test('运行中：可以取消，查看已有结果时标记临时视图', async () => {
    const { wrapper, fake, vm } = await openPage({
      'GET /tasks/:id': () => ({ ...running, result_available: true }),
    })

    expect(wrapper.findAll('button').map((button) => button.text())).toContain('取消剩余任务')
    expect(wrapper.find('a.el-button').text()).toBe('查看已有结果（临时视图）')

    await vm.cancel()
    await settle()

    expect(ElMessageBox.confirm).toHaveBeenCalled()
    expect(fake.last('POST')?.path).toBe('/tasks/task_abc/cancel')
  })

  test('服务端拒绝取消：显示原因，任务状态不变', async () => {
    const { wrapper, vm } = await openPage({
      'POST /tasks/:id/cancel': () => envelope(409, 'TASK_NOT_CANCELLABLE', '任务已经结束，不能取消'),
    })

    await vm.cancel()
    await settle()

    expect(wrapper.text()).toContain('任务已经结束，不能取消（请求标识 req_fake）')
    expect(wrapper.text()).toContain('6 / 6 个地区已完成')
  })

  test('用户在确认框里放弃：什么也不发', async () => {
    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    const { fake, vm } = await openPage()

    await vm.retry()
    await settle()

    expect(fake.calls.filter((call) => call.method === 'POST')).toHaveLength(0)
  })

  test('重试与重新检查：确认后进入新任务，原任务保留', async () => {
    const { fake, vm } = await openPage()

    await vm.retry()
    await settle()
    expect(fake.last('POST')?.path).toBe('/tasks/task_abc/retry')
    expect(navigateTo).toHaveBeenLastCalledWith(`/tasks/${retried.task_id}`)
    expect(useTasksStore().recentIds).toContain(retried.task_id)

    await vm.recheck()
    await settle()
    expect(fake.last('POST')?.path).toBe('/tasks/task_abc/recheck')
  })
})
