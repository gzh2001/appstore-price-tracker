import { defineComponent, h } from 'vue'
import { describe, expect, test } from 'vitest'

import TaskProgress from '~/components/TaskProgress.vue'
import type { TaskView } from '~/types/api'
import { toApiError } from '~/utils/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi } from '../helpers/mount'

const running = fixture<TaskView>('task-running')
const queued = fixture<TaskView>('task-queued')
const finished = fixture<TaskView>('task-finished')
const unavailable = fixture<TaskView>('task-unavailable')

async function mountProgress(
  task: TaskView,
  pollError: Parameters<typeof toApiError>[0] | null = null
) {
  return mountWithApi(TaskProgress, installFakeApi({}), {
    props: { task, appName: null, ...(pollError ? { pollError: toApiError(pollError) } : {}) },
  })
}

async function show(task: TaskView, pollError: Parameters<typeof toApiError>[0] | null = null) {
  return (await mountProgress(task, pollError)).text()
}

/** 各分类的计数：文字 → 个数。 */
async function buckets(task: TaskView) {
  const wrapper = await mountProgress(task)
  const counts: Record<string, string> = {}
  for (const item of wrapper.findAll('li.progress__bucket')) {
    counts[item.find('span').text()] = item.find('strong').text()
  }
  return counts
}

describe('TaskProgress', () => {
  test('运行中：进度条、已完成数与互斥的分类', async () => {
    const text = await show(running)
    const counts = await buckets(running)

    expect(text).toContain('3 / 6 个地区已完成')
    expect(counts).toMatchObject({ 成功: '2', 失败: '1', 应用不可用: '0', 可用性未知: '0' })
    expect(Object.keys(counts)).toHaveLength(8)
    expect(text).toContain('正在抓取地区价格')
    expect(text).not.toContain('任务已完成')
  })

  test('分类加起来等于已完成', async () => {
    const progress = finished.progress

    expect(
      progress.success + progress.partial_parse + progress.no_iap + progress.not_listed +
        progress.unavailable + progress.availability_unknown + progress.failed + progress.cancelled
    ).toBe(progress.completed)
  })

  test('确认不可用算已完成，不算失败', async () => {
    const text = await show(finished)
    const counts = await buckets(finished)

    expect(text).toContain('6 / 6 个地区已完成')
    expect(counts).toMatchObject({ 应用不可用: '1', 失败: '1' }) // 韩区的网络错误才算失败
  })

  test('排队中给出排队位置', async () => {
    const text = await show(queued)

    expect(text).toContain('排队中，前面还有 1 个任务')
    expect(text).toContain('排队中，等待调度')
  })

  test('上游冷却的提示', async () => {
    const text = await show({ ...running, retry_after_seconds: 7 })

    expect(text).toContain('上游限流，约 7 秒后重试')
  })

  test('结束后的说明', async () => {
    expect(await show(finished)).toContain('任务已完成，部分地区没有拿到结果')
    expect(await show({ ...finished, status: 'SUCCEEDED' })).toContain('任务已完成')
    expect(await show({ ...finished, status: 'INTERRUPTED' })).toContain('任务被中断')
    expect(await show({ ...finished, status: 'INTERRUPTED' })).toContain('可以重试没完成的地区')
  })

  test('全部不可用：任务成功结束但没有有效价格', async () => {
    const text = await show(unavailable)
    const counts = await buckets(unavailable)

    expect(text).toContain('1 / 1 个地区已完成')
    expect(counts).toMatchObject({ 应用不可用: '1', 失败: '0' })
    expect(text).toContain('所选地区都确认不可用，没有有效价格')
  })

  test('有应用名称时用名称做标题', async () => {
    const wrapper = await mountWithApi(TaskProgress, installFakeApi({}), {
      props: { task: finished, appName: 'Juno: New Origins' },
    })

    expect(wrapper.text()).toContain('Juno: New Origins')
  })

  test('轮询出错时说明并会自动重试', async () => {
    const text = await show(running, { status: 503 })

    expect(text).toContain('进度暂时取不到')
    expect(text).toContain('会自动重试')
  })

  test('操作区交给页面填充', async () => {
    const Parent = defineComponent({
      setup: () => () => h(TaskProgress, { task: running }, { actions: () => h('button', '取消剩余任务') }),
    })
    const wrapper = await mountWithApi(Parent, installFakeApi({}))

    expect(wrapper.text()).toContain('取消剩余任务')
  })
})
