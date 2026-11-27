import { describe, expect, test, vi } from 'vitest'

import AppSearchForm from '~/components/AppSearchForm.vue'
import type { CurrencyList, StorefrontList, TaskCreated } from '~/types/api'
import { usePreferencesStore } from '~/stores/preferences'
import { useTasksStore } from '~/stores/tasks'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type Handler } from '../helpers/fakeApi'
import { deferred, mountWithApi, settle } from '../helpers/mount'

const storefronts = fixture<StorefrontList>('storefronts').items
const currencies = fixture<CurrencyList>('currencies')
const created = fixture<TaskCreated>('task-created')
const LINK = 'https://apps.apple.com/jp/app/id6475594930'

async function mountForm(routes: Record<string, Handler> = {}, currency: string[] | null = currencies.currencies) {
  const fake = installFakeApi({ 'POST /tasks': () => created, ...routes })
  const wrapper = await mountWithApi(AppSearchForm, fake, {
    props: { storefronts, currencies: currency ?? [], defaultCurrency: currency ? currencies.default : null },
  })
  return { wrapper, fake }
}

async function typeApp(wrapper: Awaited<ReturnType<typeof mountForm>>['wrapper'], value: string) {
  await wrapper.find('#app-input').setValue(value)
}

async function chooseScope(wrapper: Awaited<ReturnType<typeof mountForm>>['wrapper'], value: string) {
  const radio = wrapper.find(`input[type="radio"][value="${value}"]`)
  if (!radio.exists()) {
    throw new Error(`没有地区范围：${value}`)
  }
  await radio.setValue(true)
}

async function submit(wrapper: Awaited<ReturnType<typeof mountForm>>['wrapper']) {
  await wrapper.find('form').trigger('submit')
  await settle()
}

function buttonOf(wrapper: Awaited<ReturnType<typeof mountForm>>['wrapper']) {
  const found = wrapper.findAll('button').find((item) => item.attributes('type') === 'submit')
  if (!found) {
    throw new Error('没有提交按钮')
  }
  return found
}

describe('AppSearchForm 的默认值', () => {
  test('默认选常用地区与服务端给的默认货币', async () => {
    const { wrapper } = await mountForm()

    expect(wrapper.text()).toContain('常用地区（6）')
    expect(wrapper.text()).toContain('已选 6 个地区：中国大陆、中国香港、美国、日本、土耳其、印度')
    expect(wrapper.text()).toContain('全部已启用地区（20）')
    await submit(wrapper)
    expect((wrapper.vm as unknown as { currency: string }).currency).toBe('CNY')
  })

  test('上次选过的地区与货币会被记住', async () => {
    localStorage.setItem('apt:preferences', JSON.stringify({ defaultRegions: ['de'], targetCurrency: 'EUR' }))

    const { wrapper } = await mountForm()

    await chooseScope(wrapper, 'custom')
    expect(wrapper.text()).toContain('已选 1 个地区')
    expect((wrapper.vm as unknown as { currency: string }).currency).toBe('EUR')
  })
})

describe('AppSearchForm 的校验', () => {
  test('应用标识不合法时就地提示，不发请求', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, 'hello world')
    await submit(wrapper)

    expect(wrapper.text()).toContain('请输入合法的 App Store URL 或数字 App ID')
    expect(fake.calls).toHaveLength(0)
  })

  test('没有选地区时提示，不发请求', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, '6475594930')
    await chooseScope(wrapper, 'custom')
    const clear = wrapper.findAll('button').find((item) => item.text() === '清空')
    await clear!.trigger('click')
    await settle()
    await submit(wrapper)

    expect(wrapper.text()).toContain('请至少选择一个地区')
    expect(fake.calls).toHaveLength(0)
  })

  test('没有目标货币时提示，不发请求', async () => {
    const { wrapper, fake } = await mountForm({}, null)

    await typeApp(wrapper, '6475594930')
    await submit(wrapper)

    expect(wrapper.text()).toContain('请选择目标货币')
    expect(fake.calls).toHaveLength(0)
  })

  test('货币清单取不到时可以直接填三位代码', async () => {
    const { wrapper, fake } = await mountForm({}, null)

    await typeApp(wrapper, '6475594930')
    await wrapper.find('input[placeholder="三位货币代码，例如 CNY"]').setValue('usd')
    await submit(wrapper)

    expect((fake.last('POST', '/tasks')?.body as { target_currency: string }).target_currency).toBe('USD')
  })
})

describe('AppSearchForm 的提交', () => {
  test('提交成功：发出去的内容、记住偏好与最近查询、通知页面跳转', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, ' 6475594930 ')
    await submit(wrapper)

    expect(fake.last('POST', '/tasks')).toMatchObject({
      body: {
        app: '6475594930',
        region_mode: 'selected',
        regions: ['cn', 'hk', 'us', 'jp', 'tr', 'in'],
        target_currency: 'CNY',
        force_refresh: false,
      },
    })
    expect(wrapper.emitted('submitted')).toEqual([[created.task_id]])
    expect(useTasksStore().recentIds[0]).toBe(created.task_id)
    expect(usePreferencesStore().targetCurrency).toBe('CNY')
  })

  test('提交期间按钮禁用，重复触发也只发一次', async () => {
    const pending = deferred<TaskCreated>()
    const { wrapper, fake } = await mountForm({ 'POST /tasks': () => pending.promise })

    await typeApp(wrapper, '6475594930')
    void wrapper.find('form').trigger('submit')
    await settle()
    expect(buttonOf(wrapper).attributes('disabled')).toBeDefined()
    await wrapper.find('form').trigger('submit')
    await settle()

    expect(fake.calls).toHaveLength(1)
    pending.resolve(created)
    await settle()
    expect(buttonOf(wrapper).attributes('disabled')).toBeUndefined()
  })

  test('链接里的地区可以作为范围', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, LINK)
    expect(wrapper.text()).toContain('原链接地区（日本）')
    await chooseScope(wrapper, 'link')
    expect(wrapper.text()).toContain('已选 1 个地区：日本')
    await submit(wrapper)

    expect((fake.last('POST', '/tasks')?.body as { regions: string[] }).regions).toEqual(['jp'])
  })

  test('链接改掉以后不再停在“原链接地区”', async () => {
    const { wrapper } = await mountForm()

    await typeApp(wrapper, LINK)
    await chooseScope(wrapper, 'link')
    await typeApp(wrapper, '6475594930')
    await settle()

    const radios = wrapper.findAll('input[type="radio"]')
    const checked = (value: string) => (radios.find((radio) => radio.attributes('value') === value)!.element as HTMLInputElement).checked
    expect(checked('preset')).toBe(true)
    expect(checked('link')).toBe(false)
    expect(wrapper.text()).toContain('已选 6 个地区')
  })

  test('全部已启用地区时提示可能耗时较长', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, '6475594930')
    await chooseScope(wrapper, 'all')
    expect(wrapper.text()).toContain('地区较多，查询可能耗时较长')
    await submit(wrapper)

    expect(fake.last('POST', '/tasks')?.body).toMatchObject({ region_mode: 'all' })
  })

  test('强制刷新随请求发出', async () => {
    const { wrapper, fake } = await mountForm()

    await typeApp(wrapper, '6475594930')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await submit(wrapper)

    expect((fake.last('POST', '/tasks')?.body as { force_refresh: boolean }).force_refresh).toBe(true)
  })
})

describe('AppSearchForm 的失败处理', () => {
  test('队列已满：提示、保留输入、按 Retry-After 倒计时', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, fake } = await mountForm({
        'POST /tasks': () => envelope(429, 'QUEUE_FULL', '等待中的任务已有 1 个，队列已满', { 'Retry-After': '5' }),
      })

      await typeApp(wrapper, LINK)
      await chooseScope(wrapper, 'link')
      await wrapper.find('form').trigger('submit')
      await vi.advanceTimersByTimeAsync(0)

      expect(fake.calls).toHaveLength(1)
      expect(wrapper.text()).toContain('当前查询任务较多，请稍后重试')
      expect((wrapper.find('#app-input').element as HTMLInputElement).value).toBe(LINK)
      expect(wrapper.text()).toContain('已选 1 个地区：日本')
      expect(buttonOf(wrapper).attributes('disabled')).toBeDefined()
      expect(buttonOf(wrapper).text()).toContain('5 秒后可重试')

      await vi.advanceTimersByTimeAsync(4000)
      expect(buttonOf(wrapper).attributes('disabled')).toBeDefined()
      await vi.advanceTimersByTimeAsync(1000)
      expect(buttonOf(wrapper).attributes('disabled')).toBeUndefined()
      expect(buttonOf(wrapper).text()).toContain('开始查询')
    } finally {
      vi.useRealTimers()
    }
  })

  test('服务端判定应用标识不合法：提示跟在输入框后面', async () => {
    const { wrapper } = await mountForm({
      'POST /tasks': () => envelope(422, 'INVALID_APP', '请输入合法的 App Store URL 或数字 App ID'),
    })

    await typeApp(wrapper, '0')
    await submit(wrapper)

    const alert = wrapper.find('[role="alert"]')
    expect(alert.text()).toBe('请输入合法的 App Store URL 或数字 App ID')
    expect(wrapper.emitted('submitted')).toBeUndefined()
  })

  test('其它错误带上请求标识', async () => {
    const { wrapper } = await mountForm({
      'POST /tasks': () => envelope(503, 'NOT_READY', '服务还在启动，暂时不能接受任务'),
    })

    await typeApp(wrapper, '6475594930')
    await submit(wrapper)

    expect(wrapper.text()).toContain('服务还在启动，暂时不能接受任务（请求标识 req_fake）')
  })
})
