import { expect, test as base, type Locator, type Page } from '@playwright/test'

/** 假接口的地址（见 playwright.config.ts）。 */
export const API = 'http://127.0.0.1:4174'

export interface Scenario {
  /** 让提交任务返回“容量不足”。 */
  capacity: (on: boolean) => Promise<void>
  /** 之后新建的任务直接处于哪个阶段：运行中（默认）或全部不可用。 */
  nextPhase: (phase: 'running' | 'unavailable') => Promise<void>
  /** 让所有运行中的任务结束。 */
  finish: () => Promise<void>
  /** 不经过页面，直接向假接口建一个任务。 */
  createTask: (options?: { phase?: 'running' | 'unavailable'; regions?: string[] }) => Promise<string>
  /** 页面实际发给接口的请求。 */
  requests: () => Promise<{ method: string; path: string; query: Record<string, string>; body: unknown }[]>
}

export const test = base.extend<{ resetFakeApi: void; scenario: Scenario }>({
  // 每个用例开始前都把假接口复位：用例之间不依赖先后，单独运行任何一个用例结果都一样
  resetFakeApi: [
    async ({ request }, use) => {
      await request.post(`${API}/__control/reset`)
      await use()
    },
    { auto: true },
  ],
  scenario: async ({ request }, use) => {
    const post = (path: string, data?: unknown) => request.post(`${API}${path}`, { data })
    await use({
      capacity: async (on) => {
        await post('/__control', { capacity: on })
      },
      nextPhase: async (phase) => {
        await post('/__control', { nextPhase: phase })
      },
      finish: async () => {
        await post('/__control/finish')
      },
      createTask: async (options = {}) => {
        await post('/__control', { nextPhase: options.phase ?? 'running' })
        const response = await request.post(`${API}/api/v1/tasks`, {
          data: {
            app: '6475594930',
            region_mode: 'selected',
            regions: options.regions ?? ['us', 'gb', 'jp', 'kr', 'cn', 'tr'],
            target_currency: 'CNY',
          },
        })
        if (response.status() !== 202) {
          throw new Error(`建任务失败：${response.status()} ${await response.text()}`)
        }
        const id = (await response.json()).task_id as string
        if (options.phase !== 'running') {
          await post('/__control/finish')
        }
        return id
      },
      requests: async () => {
        const state = (await (await request.get(`${API}/__control/state`)).json()) as {
          requests: { method: string; path: string; query: Record<string, string>; body: unknown }[]
        }
        return state.requests
      },
    })
  },
})

export { expect }

/** NFR-09：页面本身不横向滚动（表格与矩阵在自己的区域里滚）。 */
export async function expectNoPageOverflow(page: Page): Promise<void> {
  const sizes = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }))
  expect(sizes.scroll, `页面横向溢出：滚动宽度 ${sizes.scroll}，视口 ${sizes.client}`).toBeLessThanOrEqual(sizes.client + 1)
}

/**
 * 展开 Element Plus 的下拉，返回它的输入框。
 * 输入框被选中的文字或占位文字盖住，真人点的是整个选择框；自动化也点那里，
 * 否则会一直等着“能点到输入框”，直到用例超时。
 */
export async function openSelect(page: Page, name: string | RegExp): Promise<Locator> {
  const combobox = page.getByRole('combobox', { name })
  await page.locator('.el-select__wrapper').filter({ has: combobox }).click()
  return combobox
}

/** 是否是手机宽度（断点与页面里的一致，见 composables/useNarrowScreen.ts）。 */
export function isNarrowViewport(page: Page): boolean {
  return (page.viewportSize()?.width ?? 1440) < 768
}
