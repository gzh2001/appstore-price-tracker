import { mountSuspended } from '@nuxt/test-utils/runtime'
import { enableAutoUnmount } from '@vue/test-utils'
import { createPinia, piniaSymbol, setActivePinia, type Pinia } from 'pinia'
import type { App, Component } from 'vue'
import { afterEach, vi } from 'vitest'

import { ApiKey, useApi } from '~/composables/useApi'

/**
 * Nuxt 的测试环境已经提供了一个 Pinia，同一个文件里的用例会共用它的状态。这里换成一个新的，
 * 让每个用例都从干净的偏好与最近查询开始。
 */
const freshPinia =
  (pinia: Pinia): { name: string; install: (app: App) => void } =>
  ({
  name: 'test-fresh-pinia',
  install(app: App) {
    delete (app._context.provides as Record<symbol, unknown>)[piniaSymbol]
    app.use(pinia)
  },
})

/** 挂载组件：接口换成替身。`options` 原样交给 mountSuspended（例如 `{ route: '/tasks/t1' }`）。 */
export async function mountWithApi(
  component: Component,
  api: { fetch: Parameters<typeof useApi>[0] },
  options: Record<string, unknown> = {}
) {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mountSuspended(component, {
    attachTo: document.body, // 弹层会挂到页面上，测试里要到 document 里去找
    ...options,
    global: {
      plugins: [freshPinia(pinia)],
      provide: { [ApiKey as symbol]: useApi(api.fetch) },
    },
  })
}

/** 一个可以稍后才给出结果的请求，用来观察“提交中”的状态。 */
export function deferred<T>(): {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (reason: unknown) => void
} {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

/** 等所有已提交的异步工作（请求返回、下一次渲染）落定。 */
export async function settle(): Promise<void> {
  if (vi.isFakeTimers()) {
    await vi.advanceTimersByTimeAsync(0)
    return
  }
  await new Promise((resolve) => setTimeout(resolve, 0))
}

// 组件挂在了页面上，用例结束要摘掉，免得弹层留到下一个用例
enableAutoUnmount(afterEach)
