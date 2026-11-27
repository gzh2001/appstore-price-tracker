/**
 * 比价结果页：从加载到切换视图、换算、导出、手动分组，以及全部不可用时的空状态。
 */

import { defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { ElMessageBox } from 'element-plus'

import type { ExchangeRatesView, MappingsView, ProductsView, StorefrontList, TaskCreated, TaskView } from '~/types/api'
import { useTasksStore } from '~/stores/tasks'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type Handler } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

vi.mock('#app/composables/router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('#app/composables/router')>()),
  navigateTo: vi.fn(),
}))

vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessageBox: { confirm: vi.fn().mockResolvedValue('confirm') },
}))

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn(), clear: vi.fn() })),
}))

import { navigateTo } from '#app/composables/router'
import ResultsPage from '~/pages/tasks/[taskId]/results.vue'

const NARROW = '\u202f'
const TASK = 'task_main'
const PAGE = defineComponent({ setup: () => () => h(ResultsPage) })
const storefronts = fixture<StorefrontList>('storefronts').items
const finished: TaskView = { ...fixture<TaskView>('task-finished'), task_id: TASK }
const unavailable: TaskView = { ...fixture<TaskView>('task-unavailable'), task_id: TASK }
const running: TaskView = { ...fixture<TaskView>('task-running'), task_id: TASK, result_available: true }

interface Stage {
  grouped: boolean
  converted: boolean
}

type PageVm = {
  refreshPrices: () => Promise<void>
  convert: (currency: string) => Promise<void>
  afterGrouping: () => Promise<void>
  doExport: (format: 'json' | 'csv') => Promise<void>
  exportQuery: (format: 'json' | 'csv') => Record<string, string | boolean | undefined>
  describeScope: (format: 'json' | 'csv') => string
  retry: () => Promise<void>
  recheck: () => Promise<void>
  view: 'comparison' | 'matrix' | 'unmatched'
}

async function open(routes: (stage: Stage) => Record<string, Handler> = () => ({}), path = `/tasks/${TASK}/results`) {
  const stage: Stage = { grouped: false, converted: false }
  const fake = installFakeApi({
    'GET /tasks/:id': () => finished,
    'GET /tasks/:id/regions': () => fixture('regions-final'),
    'GET /tasks/:id/products': () => (stage.converted ? fixture('products-after-conversion') : fixture('products')),
    'GET /tasks/:id/comparison': (call) =>
      stage.converted
        ? fixture('comparison-after-conversion')
        : stage.grouped
          ? fixture('comparison-after')
          : call.query.baseline_region === 'cn'
            ? fixture('comparison-baseline-cn')
            : fixture('comparison'),
    'GET /tasks/:id/matrix': () => fixture('matrix'),
    'GET /tasks/:id/unmatched': () => (stage.grouped ? fixture('unmatched-after') : fixture('unmatched')),
    'GET /apps/:id': () => fixture('app'),
    'GET /apps/:id/mappings': (call, params) =>
      call.method === 'PUT' ? fixture('mappings-after') : { app_id: params.id, version: 0, groups: [] },
    'GET /storefronts': () => fixture('storefronts'),
    'GET /currencies': () => fixture('currencies'),
    'GET /exchange-rates': (call) => ({ ...fixture<ExchangeRatesView>('exchange-rates'), base: call.query.base }),
    'POST /tasks': () => ({ ...fixture<TaskCreated>('task-created'), task_id: 'task_fresh' }),
    'POST /tasks/:id/conversions': () => fixture('conversion'),
    'POST /tasks/:id/recompare': () => fixture('recompare'),
    'POST /tasks/:id/retry': () => ({ ...fixture<TaskView>('retry'), task_id: 'task_retry' }),
    'POST /tasks/:id/recheck': () => ({ ...fixture<TaskView>('recheck'), task_id: 'task_recheck' }),
    ...routes(stage),
  })
  const wrapper = await mountWithApi(PAGE, fake, { route: path })
  await settle()
  await settle()
  await settle()
  const vm = wrapper.findComponent(ResultsPage).vm as unknown as PageVm
  return { wrapper, fake, stage, vm }
}

async function deepSettle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await settle()
  }
}

beforeEach(() => {
  vi.mocked(navigateTo).mockReset()
  vi.mocked(navigateTo).mockResolvedValue(undefined as never)
  vi.mocked(ElMessageBox.confirm).mockClear()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('比价结果页', () => {
  test('任务不存在', async () => {
    const { wrapper } = await open(() => ({ 'GET /tasks/:id': () => envelope(404, 'TASK_NOT_FOUND', '任务不存在') }))

    expect(wrapper.text()).toContain('任务不存在')
    expect(wrapper.find('a').attributes('href')).toBe('/')
  })

  test('应用头部、概览、图表、明细表与汇率信息', async () => {
    const { wrapper } = await open()
    const text = wrapper.text()

    expect(text).toContain('Juno: New Origins')
    expect(text).toContain('有效比价 2 / 请求 6')
    expect(text).toContain('查看异常地区（4）')
    expect(text).toContain('最低折算价格')
    expect(text).toContain(`0.199${NARROW}CNY`)
    expect(text).toContain('美国 US')
    expect(text).toContain('未选择基准地区')
    expect(text).toContain('地区价格分布')
    expect(text).toContain('价格明细')
    expect(text).toContain('— 应用未上架/不可用')
    expect(text).toContain('汇率信息')
    expect(text).toContain('标价不等于实际支付成本')
    expect(wrapper.find('#unmatched').exists()).toBe(false) // 默认在“单商品比价”
    expect(wrapper.text()).toContain('未匹配商品（1）')
  })

  test('切换到地区矩阵与未匹配视图', async () => {
    const { wrapper, vm } = await open()

    vm.view = 'matrix'
    await deepSettle()
    expect(wrapper.text()).toContain('地区 × 商品价格矩阵')
    expect(wrapper.text()).toContain('最低')
    expect(wrapper.text()).toContain('— 缺汇率')

    vm.view = 'unmatched'
    await deepSettle()
    expect(wrapper.text()).toContain('広告削除')
    expect(wrapper.text()).toContain('异常地区')
    expect(wrapper.text()).toContain('韩国 KR')
  })

  test('“查看异常地区”直接跳到未匹配视图', async () => {
    const { wrapper } = await open()

    const link = wrapper.findAll('a').find((item) => item.text().includes('查看异常地区'))
    await link!.trigger('click')
    await deepSettle()

    expect(wrapper.text()).toContain('広告削除')
  })

  test('基准地区不可用：说明原因，不换成别的地区（AC-35）', async () => {
    const { wrapper, fake, vm } = await open()

    // 基准地区是页面里 v-model 绑定的值
    ;(vm as unknown as { data: { baseline: { value: string } } }).data.baseline.value = 'cn'
    await deepSettle()

    expect(fake.last('GET', `/tasks/${TASK}/comparison`)?.query).toMatchObject({ baseline_region: 'cn' })
    expect(wrapper.text()).toContain('基准地区不可用，无法计算差价')
  })

  test('换一种目标货币：建立换算版本', async () => {
    const { wrapper, fake, stage, vm } = await open()

    stage.converted = true
    await vm.convert('USD')
    await deepSettle()

    expect(fake.last('POST')?.path).toBe(`/tasks/${TASK}/conversions`)
    expect(wrapper.text()).toContain('已按 USD 换算')
    expect(wrapper.text()).toContain(`1.99${NARROW}USD`) // 美区与目标货币相同，不经过汇率
  })

  test('换算失败时把原因留在页面上', async () => {
    const { wrapper, vm } = await open(() => ({ 'POST /tasks/:id/conversions': () => envelope(503, 'EXCHANGE_UNAVAILABLE', '汇率提供方暂不可用') }))

    await vm.convert('USD')
    await deepSettle()

    expect(wrapper.text()).toContain('汇率提供方暂不可用（请求标识 req_fake）')
  })

  test('导出：先说明范围，再从导出接口下载当前版本', async () => {
    const { fake, vm } = await open()
    const clicked: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(`${this.getAttribute('href')}`)
    })

    expect(vm.describeScope('csv')).toBe(
      '商品「Remove Ads」的地区价格（CSV），目标货币 CNY，范围：全部 6 个请求地区'
    )
    await vm.doExport('csv')
    await deepSettle()

    expect(ElMessageBox.confirm).toHaveBeenCalledWith(expect.stringContaining('将导出商品「Remove Ads」'), '确认导出的范围', expect.anything())
    expect(clicked[0]).toContain(`/api/v1/tasks/${TASK}/export?format=csv`)
    const listing = fixture<ProductsView>('products')
    expect(clicked[0]).toContain(`result_version=${encodeURIComponent(listing.result_version)}`)
    expect(clicked[0]).toContain(`product_id=${encodeURIComponent(listing.products[2].id)}`)
    expect(fake.calls.some((call) => call.path.endsWith('/export'))).toBe(false) // 浏览器直接请求，不经接口客户端
  })

  test('刷新价格：同一应用、地区与目标货币的新任务', async () => {
    const { fake, vm } = await open()

    await vm.refreshPrices()
    await deepSettle()

    expect(fake.last('POST')?.path).toBe('/tasks')
    expect(fake.last('POST')?.body).toMatchObject({
      app: finished.app_id,
      region_mode: 'selected',
      regions: finished.requested_regions,
      target_currency: 'CNY',
      force_refresh: true,
    })
    expect(navigateTo).toHaveBeenLastCalledWith('/tasks/task_fresh')
    expect(useTasksStore().recentIds[0]).toBe('task_fresh')
  })

  test('异常地区的重试与重新检查：进入新任务', async () => {
    const { vm } = await open()

    await vm.retry()
    await deepSettle()
    expect(navigateTo).toHaveBeenLastCalledWith('/tasks/task_retry')

    await vm.recheck()
    await deepSettle()
    expect(navigateTo).toHaveBeenLastCalledWith('/tasks/task_recheck')
  })

  test('手动分组（AC-24）：保存分组后重新归并，结果随之更新', async () => {
    const { wrapper, fake, stage, vm } = await open()
    vm.view = 'unmatched'
    await deepSettle()

    const unmatched = wrapper.findComponent({ name: 'UnmatchedProducts' })
    expect(wrapper.text()).toContain('没有其他地区的同名条目')

    // 归组对话框里“并入已有商品”的保存由对话框自己的测试覆盖；这里走通页面这一段
    stage.grouped = true
    unmatched.vm.$emit('grouped', fixture<MappingsView>('mappings-after'))
    await deepSettle()
    await deepSettle()

    expect(fake.last('POST')?.path).toBe(`/tasks/${TASK}/recompare`)
    expect(wrapper.text()).toContain('已按新的人工分组重新归并')
    expect(wrapper.text()).not.toContain('広告削除')
  })

  test('任务没结束时标记为临时视图', async () => {
    const { wrapper } = await open(() => ({ 'GET /tasks/:id': () => running }))

    expect(wrapper.text()).toContain('临时视图')
    expect(wrapper.text()).toContain('查看进度')
  })

  test('临时视图等任务结束后换成最终结果', async () => {
    vi.useFakeTimers()
    let calls = 0
    const { wrapper } = await open(() => ({
      'GET /tasks/:id': () => (++calls === 1 ? running : finished),
      'GET /tasks/:id/comparison': () => (calls === 1 ? fixture('comparison') : fixture('comparison-after')),
    }))
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(2000)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)

    expect(wrapper.text()).not.toContain('临时视图')
    expect(calls).toBeGreaterThanOrEqual(2)
  })

  test('所选地区全部不可用（AC-32）：保留地区清单，隐藏图表与最低价卡片', async () => {
    const { wrapper, vm } = await open(
      () => ({
        'GET /tasks/:id': () => unavailable,
        'GET /tasks/:id/regions': () => fixture('regions-unavailable'),
      }),
      '/tasks/task_unavailable/results'
    )
    const text = wrapper.text()

    expect(text).toContain('所选地区均未发现可用应用（已确认不可用）')
    expect(text).toContain('中国大陆')
    expect(text).toContain('应用未上架/不可用')
    expect(text).not.toContain('地区价格分布')
    expect(text).not.toContain('最低折算价格')
    expect(text).toContain('重新选择地区')
    expect(text).toContain('重新检查不可用地区')
    expect(text).not.toContain('重试失败地区')
    expect(vm.describeScope('json')).toContain('全部商品的地区价格')
  })
})
