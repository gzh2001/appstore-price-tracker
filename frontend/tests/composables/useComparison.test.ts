/**
 * 一个任务的比价数据：加载、换商品与基准地区、换算、重新归并。
 */

import { effectScope, nextTick } from 'vue'
import { describe, expect, test } from 'vitest'

import type {
  ComparisonView,
  ExchangeRatesView,
  MappingsView,
  ProductsView,
  TaskView,
  VersionView,
} from '~/types/api'
import { useApi } from '~/composables/useApi'
import { useComparison } from '~/composables/useComparison'
import { fixture } from '../helpers/fixtures'
import { envelope, installFakeApi, type Handler } from '../helpers/fakeApi'

const finished = fixture<TaskView>('task-finished')
const unavailable = fixture<TaskView>('task-unavailable')
const running = fixture<TaskView>('task-running')
const products = fixture<ProductsView>('products')
const comparison = fixture<ComparisonView>('comparison')
const afterGrouping = fixture<ComparisonView>('comparison-after')
const afterConversion = fixture<ComparisonView>('comparison-after-conversion')
const removeAds = products.products.find((product) => product.key === 'name:remove ads')!
const career = products.products.find((product) => product.key === 'name:career bundle')!

interface Stage {
  converted: boolean
}

function create(routes: (stage: Stage) => Record<string, Handler> = () => ({})) {
  const stage: Stage = { converted: false }
  const fake = installFakeApi({
    'GET /tasks/:id': () => finished,
    'GET /tasks/:id/regions': () => fixture('regions-final'),
    'GET /tasks/:id/products': () => (stage.converted ? fixture('products-after-conversion') : products),
    'GET /tasks/:id/comparison': (call) =>
      stage.converted
        ? afterConversion
        : call.query.product_id === career.id
          ? { ...comparison, product: { ...comparison.product, id: career.id, name: career.name } }
          : comparison,
    'GET /tasks/:id/matrix': () => fixture('matrix'),
    'GET /tasks/:id/unmatched': () => fixture('unmatched'),
    'GET /apps/:id': () => fixture('app'),
    'GET /apps/:id/mappings': () => fixture('mappings'),
    'GET /exchange-rates': (call) => ({ ...fixture<ExchangeRatesView>('exchange-rates'), base: call.query.base }),
    'POST /tasks/:id/conversions': () => fixture('conversion'),
    'POST /tasks/:id/recompare': () => fixture('recompare'),
    ...routes(stage),
  })
  const scope = effectScope()
  const data = scope.run(() => useComparison(() => finished.task_id, useApi(fake.fetch)))!
  return { fake, data, stage, stop: () => scope.stop() }
}

/** 等几轮请求与它们触发的重新加载落定。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 12; i++) {
    await Promise.resolve()
    await nextTick()
  }
}

describe('useComparison 的加载', () => {
  test('一次把任务、地区、应用、商品与比价数据都取回来', async () => {
    const { data, fake, stop } = create()
    await data.load()
    await settle()

    expect(data.task.value?.task_id).toBe(finished.task_id)
    expect(data.regions.value).toHaveLength(6)
    expect(data.app.value?.name).toBe('Juno: New Origins')
    expect(data.products.value?.result_version).toBe(products.result_version)
    expect(data.productId.value).toBe(removeAds.id) // 默认选中接口挑的第一个有有效价格的
    expect(data.comparison.value?.product.id).toBe(removeAds.id)
    expect(data.matrix.value?.rows).toHaveLength(6)
    expect(data.unmatched.value?.items).toHaveLength(1)
    expect(data.mappings.value).toEqual([])
    expect(data.rates.value?.base).toBe('CNY')
    expect(data.hasResult.value).toBe(true)
    expect(data.validCount.value).toBe(2)
    expect(data.loading.value).toBe(false)
    expect(fake.last('GET', '/exchange-rates')?.query).toMatchObject({ base: 'CNY', currencies: 'GBP,JPY,TRY,USD' })
    stop()
  })

  test('默认商品只查一次比价', async () => {
    const { data, fake, stop } = create()
    await data.load()
    await settle()

    expect(fake.calls.filter((call) => call.path.endsWith('/comparison'))).toHaveLength(1)
    stop()
  })

  test('所选地区全部不可用：没有比价结果', async () => {
    const { data, stop } = create(() => ({
      'GET /tasks/:id': () => unavailable,
      'GET /tasks/:id/regions': () => fixture('regions-unavailable'),
    }))
    await data.load()

    expect(data.task.value?.result_status).toBe('NO_COMPARABLE_PRICES')
    expect(data.hasResult.value).toBe(false)
    expect(data.regions.value).toHaveLength(1)
    expect(data.loading.value).toBe(false)
    stop()
  })

  test('任务不存在', async () => {
    const { data, stop } = create(() => ({ 'GET /tasks/:id': () => envelope(404, 'TASK_NOT_FOUND', '任务不存在') }))
    await data.load()

    expect(data.error.value).toMatchObject({ status: 404, code: 'TASK_NOT_FOUND' })
    expect(data.task.value).toBeNull()
    stop()
  })

  test('商品列表取不到时记为结果的错误', async () => {
    const { data, stop } = create(() => ({
      'GET /tasks/:id/products': () => envelope(404, 'RESULT_NOT_FOUND', '任务还没有可比的结果'),
    }))
    await data.load()

    expect(data.hasResult.value).toBe(false)
    expect(data.resultError.value).toMatchObject({ status: 404, code: 'RESULT_NOT_FOUND' })
    stop()
  })

  test('汇率明细取不到不影响比价结果', async () => {
    const { data, stop } = create(() => ({ 'GET /exchange-rates': () => envelope(503, 'EXCHANGE_UNAVAILABLE', '汇率提供方暂不可用') }))
    await data.load()
    await settle()

    expect(data.rates.value).toBeNull()
    expect(data.comparison.value).not.toBeNull()
    expect(data.resultError.value).toBeNull()
    stop()
  })
})

describe('useComparison 的切换', () => {
  test('切换商品：只重读比价结果，不碰任务', async () => {
    const { data, fake, stop } = create()
    await data.load()
    await settle()
    const before = fake.calls.length

    data.productId.value = career.id
    await settle()

    expect(fake.calls.slice(before).map((call) => call.path)).not.toContain(`/tasks/${finished.task_id}`)
    expect(fake.last('GET', `/tasks/${finished.task_id}/comparison`)?.query).toMatchObject({ product_id: career.id, page_size: '200' })
    expect(data.comparison.value?.product.name).toBe(career.name)
    stop()
  })

  test('切换基准地区', async () => {
    const { data, fake, stop } = create()
    await data.load()
    await settle()

    data.baseline.value = 'cn'
    await settle()

    expect(fake.last('GET', `/tasks/${finished.task_id}/comparison`)?.query).toMatchObject({ baseline_region: 'cn' })
    stop()
  })

  test('换一种目标货币：建立换算版本，不重新抓取', async () => {
    const converted = fixture<VersionView>('conversion')
    const { data, fake, stage, stop } = create()
    await data.load()
    await settle()

    stage.converted = true
    await data.convert('USD')
    await settle()

    expect(fake.last('POST')?.path).toBe(`/tasks/${finished.task_id}/conversions`)
    expect(fake.last('POST')?.body).toEqual({ target_currency: 'USD' })
    expect(data.targetCurrency.value).toBe('USD')
    expect(data.resultVersion.value).toBe(converted.result_version)
    expect(data.productId.value).toBe(removeAds.id) // 换算后还停在那个商品上
    expect(data.rates.value?.base).toBe('USD')
    expect(fake.calls.some((call) => call.method === 'POST' && call.path === '/tasks')).toBe(false)
    stop()
  })

  test('人工分组变了之后重新归并', async () => {
    const recompared = fixture<VersionView>('recompare')
    const { data, fake, stop } = create(() => ({
      'GET /tasks/:id/products': () => fixture('products-after'),
      'GET /tasks/:id/comparison': () => afterGrouping,
      'GET /apps/:id/mappings': () => fixture('mappings-after'),
    }))
    await data.load()
    await settle()

    await data.recompare()
    await settle()

    expect(fake.last('POST')?.path).toBe(`/tasks/${finished.task_id}/recompare`)
    expect(data.resultVersion.value).toBe(recompared.result_version)
    expect(data.mappings.value).toHaveLength((fixture<MappingsView>('mappings-after')).groups.length)
    stop()
  })

  test('任务没结束时也能读到临时结果', async () => {
    const { data, stop } = create(() => ({ 'GET /tasks/:id': () => ({ ...running, result_available: true }) }))
    await data.load()

    expect(data.task.value?.status).toBe('RUNNING')
    expect(data.hasResult.value).toBe(true)
    stop()
  })

  test('换算失败时错误往外抛，由页面展示', async () => {
    const { data, stop } = create(() => ({ 'POST /tasks/:id/conversions': () => envelope(503, 'EXCHANGE_UNAVAILABLE', '汇率提供方暂不可用') }))
    await data.load()
    await settle()

    await expect(data.convert('USD')).rejects.toMatchObject({ code: 'EXCHANGE_UNAVAILABLE' })
    expect(data.targetCurrency.value).toBe('CNY')
    stop()
  })
})
