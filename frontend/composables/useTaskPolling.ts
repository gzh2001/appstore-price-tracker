/**
 * 任务进度的轮询。
 *
 * 任务未结束时每 2 秒查询一次；页面不可见时放慢；一次查询失败后间隔加倍，成功后恢复；
 * 任务进入终态、所在的组件卸载或路由离开时停止。用 setTimeout 串起来，上一次请求没回来
 * 不会叠上下一次。
 */

import { onScopeDispose, ref, type Ref } from 'vue'

import { asApiError, type ApiError } from '~/utils/api'

export interface PollingOptions {
  intervalMs?: number
  hiddenIntervalMs?: number
  maxIntervalMs?: number
  /** 页面当前是否可见；默认看 document.visibilityState。 */
  isVisible?: () => boolean
}

export interface TaskPolling {
  start: () => void
  stop: () => void
  running: Ref<boolean>
  error: Ref<ApiError | null>
  /** 连续失败的次数。 */
  failures: Ref<number>
  /** 立刻再查一次（页面重新可见时用）；已经有查询在进行时不重复发。 */
  pollNow: () => Promise<void>
}

export function useTaskPolling(
  task: () => Promise<void>,
  shouldStop: () => boolean,
  options: PollingOptions = {}
): TaskPolling {
  const interval = options.intervalMs ?? 2000
  const hiddenInterval = options.hiddenIntervalMs ?? 10000
  const maxInterval = options.maxIntervalMs ?? 30000
  const isVisible =
    options.isVisible ?? (() => typeof document === 'undefined' || document.visibilityState !== 'hidden')

  const running = ref(false)
  const error = ref<ApiError | null>(null)
  const failures = ref(0)
  let timer: ReturnType<typeof setTimeout> | null = null
  let active = false
  let inFlight: Promise<void> | null = null

  function nextDelay(): number {
    const base = isVisible() ? interval : hiddenInterval
    return Math.min(base * 2 ** failures.value, maxInterval)
  }

  function schedule(): void {
    if (timer !== null) {
      clearTimeout(timer)
    }
    timer = setTimeout(() => {
      timer = null
      void tick()
    }, nextDelay())
  }

  async function tick(): Promise<void> {
    if (!active) {
      return
    }
    try {
      await task()
      failures.value = 0
      error.value = null
    } catch (caught) {
      failures.value += 1
      error.value = asApiError(caught)
    }
    if (!active) {
      return
    }
    if (shouldStop()) {
      stop()
      return
    }
    schedule()
  }

  /** 发起一次查询并记在 inFlight 上，结束时清掉，pollNow 据此判断是否有查询在进行。 */
  function launch(): Promise<void> {
    const run = tick().finally(() => {
      if (inFlight === run) {
        inFlight = null
      }
    })
    inFlight = run
    return run
  }

  function start(): void {
    if (active) {
      return
    }
    active = true
    running.value = true
    void launch()
  }

  function stop(): void {
    active = false
    running.value = false
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  async function pollNow(): Promise<void> {
    if (!active || inFlight) {
      return
    }
    await launch()
  }

  function onVisibilityChange(): void {
    if (isVisible()) {
      void pollNow()
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibilityChange)
  }
  onScopeDispose(() => {
    stop()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  })

  return { start, stop, running, error, failures, pollNow }
}
