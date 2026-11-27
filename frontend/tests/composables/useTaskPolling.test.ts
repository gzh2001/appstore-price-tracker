import { effectScope } from 'vue'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { useApi } from '~/composables/useApi'
import { useTaskPolling } from '~/composables/useTaskPolling'
import { asApiError } from '~/utils/api'
import { envelope, installFakeApi } from '../helpers/fakeApi'

function setup(options: { visible?: boolean; response?: () => Promise<void> } = {}) {
  const scope = effectScope()
  const visible = { value: options.visible ?? true }
  const task = vi.fn(options.response ?? (async () => {}))
  let finished = false
  const polling = scope.run(() =>
    useTaskPolling(task, () => finished, { isVisible: () => visible.value })
  )!
  return { polling, task, visible, finish: () => (finished = true), stop: () => scope.stop() }
}

async function flush(): Promise<void> {
  // 让任务、它的后续调度与 nextDelay 都跑完
  for (let i = 0; i < 5; i++) {
    await Promise.resolve()
  }
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useTaskPolling', () => {
  test('一开始就查一次，之后每 2 秒一次', async () => {
    const { polling, task, stop } = setup()
    polling.start()
    await flush()

    expect(task).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(2000)
    expect(task).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(6000)
    expect(task).toHaveBeenCalledTimes(5)
    stop()
  })

  test('页面不可见时放慢到 10 秒一次', async () => {
    const { polling, task, visible, stop } = setup({ visible: false })
    polling.start()
    await flush()

    await vi.advanceTimersByTimeAsync(9000)
    expect(task).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(task).toHaveBeenCalledTimes(2)
    stop()
    void visible
  })

  test('任务进入终态后停止', async () => {
    const { polling, task, finish, stop } = setup({ response: async () => {} })
    polling.start()
    await flush()
    finish()
    await vi.advanceTimersByTimeAsync(2000)
    await flush()

    expect(task).toHaveBeenCalledTimes(2)
    expect(polling.running.value).toBe(false)
    await vi.advanceTimersByTimeAsync(10000)
    expect(task).toHaveBeenCalledTimes(2)
    stop()
  })

  test('一次查询失败后间隔加倍，成功后恢复', async () => {
    let fail = true
    const { polling, task, stop } = setup({
      response: async () => {
        if (fail) {
          throw new Error('boom')
        }
      },
    })
    polling.start()
    await flush()

    expect(polling.failures.value).toBe(1)
    expect(polling.error.value).not.toBeNull()
    await vi.advanceTimersByTimeAsync(3999) // 第一次失败后：2 秒加倍成 4 秒
    expect(task).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(task).toHaveBeenCalledTimes(2)
    expect(polling.failures.value).toBe(2) // 第二次失败后：8 秒
    fail = false
    await vi.advanceTimersByTimeAsync(7999)
    expect(task).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(task).toHaveBeenCalledTimes(3)
    expect(polling.failures.value).toBe(0)
    expect(polling.error.value).toBeNull()
    await vi.advanceTimersByTimeAsync(2000)
    expect(task).toHaveBeenCalledTimes(4)
    stop()
  })

  test('连续失败的间隔最长 30 秒', async () => {
    const { polling, task, stop } = setup({
      response: async () => {
        throw new Error('always')
      },
    })
    polling.start()
    await flush()
    for (const [step, expected] of [
      [4000, 2],
      [8000, 3],
      [16000, 4],
      [30000, 5],
    ] as const) {
      await vi.advanceTimersByTimeAsync(step - 1)
      expect(task).toHaveBeenCalledTimes(expected - 1)
      await vi.advanceTimersByTimeAsync(1)
      expect(task).toHaveBeenCalledTimes(expected)
    }
    stop()
  })

  test('停止后不再发请求，已经排定的那一次也取消', async () => {
    const { polling, task, stop } = setup()
    polling.start()
    await flush()
    polling.stop()
    await vi.advanceTimersByTimeAsync(60000)

    expect(task).toHaveBeenCalledTimes(1)
    expect(polling.running.value).toBe(false)
    stop()
  })

  test('所在的作用域结束时自动停止', async () => {
    const { polling, task, stop } = setup()
    polling.start()
    await flush()
    stop()
    await vi.advanceTimersByTimeAsync(60000)

    expect(task).toHaveBeenCalledTimes(1)
  })

  test('页面重新可见时立刻查一次，已有查询在进行时不重复', async () => {
    let release!: () => void
    const { polling, task, visible, stop } = setup({
      response: () =>
        new Promise<void>((resolve) => {
          release = resolve
        }),
    })
    visible.value = false
    polling.start()
    await flush()
    expect(task).toHaveBeenCalledTimes(1)

    visible.value = true
    document.dispatchEvent(new Event('visibilitychange')) // 上一次还没返回：不重复发
    await flush()
    expect(task).toHaveBeenCalledTimes(1)

    release()
    await flush() // 上一次返回了，按正常间隔排定下一次
    expect(task).toHaveBeenCalledTimes(1)

    document.dispatchEvent(new Event('visibilitychange')) // 现在空闲：立刻查
    await flush()
    expect(task).toHaveBeenCalledTimes(2)
    stop()
  })

  test('重复调用 start 不会并行两轮', async () => {
    const { polling, task, stop } = setup()
    polling.start()
    polling.start()
    await flush()
    await vi.advanceTimersByTimeAsync(2000)
    await flush()

    expect(task).toHaveBeenCalledTimes(2)
    stop()
  })
})

describe('轮询里的错误', () => {
  test('接口的错误信封被整理成错误对象', async () => {
    const fake = installFakeApi({ 'GET /tasks': () => envelope(503, 'NOT_READY', '服务还在启动', { 'Retry-After': '2' }) })
    const api = useApi(fake.fetch)
    const { polling, stop } = setup({ response: () => api.get('/tasks') })
    polling.start()
    await flush()

    expect(asApiError(polling.error.value).message).toBe('服务还在启动')
    expect(polling.error.value).toMatchObject({ status: 503, code: 'NOT_READY', retryAfter: 2 })
    stop()
  })
})
