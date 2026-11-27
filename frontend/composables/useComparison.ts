/**
 * 一个任务的比价数据：任务、地区记录、应用信息、标准商品，以及当前商品与基准地区下的比价结果、
 * 矩阵、未匹配清单、人工分组与汇率。
 *
 * 这里只负责取数与换版本（换算、重新归并），不做任何价格计算：金额、排名与差价都来自接口。
 */

import { computed, nextTick, ref, watch } from 'vue'

import type {
  AppView,
  ComparisonView,
  ExchangeRatesView,
  MappingGroup,
  MappingsView,
  MatrixView,
  ProductsView,
  RegionList,
  RegionView,
  TaskView,
  UnmatchedView,
  VersionView,
} from '~/types/api'
import { useApiClient, type Api } from '~/composables/useApi'
import { asApiError, type ApiError } from '~/utils/api'

/** 一次把一个商品的全部条目取回来（接口一页最多 200 条，一个任务最多 200 个地区）。 */
const PAGE_SIZE = 200

/** `api` 一般不传（页面里由注入的接口客户端提供）；测试可以直接给一个。 */
export function useComparison(taskId: () => string, api: Api = useApiClient()) {

  const task = ref<TaskView | null>(null)
  const app = ref<AppView | null>(null)
  const regions = ref<RegionView[]>([])
  const products = ref<ProductsView | null>(null)
  const comparison = ref<ComparisonView | null>(null)
  const matrix = ref<MatrixView | null>(null)
  const unmatched = ref<UnmatchedView | null>(null)
  const mappings = ref<MappingGroup[]>([])
  const rates = ref<ExchangeRatesView | null>(null)

  /** 选中的标准商品；空串表示还没选，由接口取第一个有有效价格的。 */
  const productId = ref('')
  /** 基准地区；空串表示不比较。 */
  const baseline = ref('')

  /** 正在记下接口挑的默认商品：这期间不要把变化当成用户切换。 */
  const choosing = ref(false)
  const loading = ref(false)
  const resultLoading = ref(false)
  const error = ref<ApiError | null>(null)
  const resultError = ref<ApiError | null>(null)

  const appId = computed(() => task.value?.app_id ?? '')
  const targetCurrency = computed(() => products.value?.target_currency ?? task.value?.target_currency ?? '')
  const resultVersion = computed(() => products.value?.result_version ?? null)
  /** 任务有可比的结果（哪怕只有一个地区）。 */
  const hasResult = computed(() => comparison.value !== null)
  const validCount = computed(() => comparison.value?.scope.comparable_regions ?? 0)

  async function loadRates(): Promise<void> {
    const currencies = new Set<string>()
    for (const row of matrix.value?.rows ?? []) {
      for (const cell of row.cells) {
        if (cell.currency && cell.currency !== targetCurrency.value) {
          currencies.add(cell.currency)
        }
      }
    }
    if (currencies.size === 0) {
      rates.value = null
      return
    }
    try {
      rates.value = await api.get<ExchangeRatesView>('/exchange-rates', {
        base: targetCurrency.value,
        currencies: [...currencies].sort(),
      })
    } catch {
      rates.value = null // 汇率明细取不到不影响比价结果；概览里的过期标记来自比价结果本身
    }
  }

  async function loadResult(): Promise<void> {
    const id = taskId()
    if (products.value === null) {
      return
    }
    resultLoading.value = true
    resultError.value = null
    try {
      const view = await api.get<ComparisonView>(`/tasks/${id}/comparison`, {
        product_id: productId.value || undefined,
        baseline_region: baseline.value || undefined,
        page_size: PAGE_SIZE,
      })
      if (!productId.value) {
        // 接口替我们挑了默认商品；记下来，但不要再触发一次加载
        choosing.value = true
        productId.value = view.product.id
        await nextTick()
        choosing.value = false
      }
      comparison.value = view
      const [grid, list, groups] = await Promise.all([
        api.get<MatrixView>(`/tasks/${id}/matrix`),
        api.get<UnmatchedView>(`/tasks/${id}/unmatched`),
        api.get<MappingsView>(`/apps/${appId.value}/mappings`),
      ])
      matrix.value = grid
      unmatched.value = list
      mappings.value = groups.groups
      await loadRates()
    } catch (caught) {
      resultError.value = asApiError(caught)
    } finally {
      resultLoading.value = false
    }
  }

  // 换了商品或基准地区：不重新抓取，只重读比价结果
  watch([productId, baseline], () => {
    if (!choosing.value) {
      void loadResult()
    }
  })

  async function load(): Promise<void> {
    const id = taskId()
    loading.value = true
    error.value = null
    task.value = null
    products.value = null
    comparison.value = null
    try {
      const [detail, list] = await Promise.all([
        api.get<TaskView>(`/tasks/${id}`),
        api.get<RegionList>(`/tasks/${id}/regions`),
      ])
      task.value = detail
      regions.value = list.items
      if (!detail.result_available) {
        return // 全部不可用，或者还没有结果
      }
      const [listing, info] = await Promise.allSettled([
        api.get<ProductsView>(`/tasks/${id}/products`),
        api.get<AppView>(`/apps/${detail.app_id}`),
      ])
      app.value = info.status === 'fulfilled' ? info.value : null
      if (listing.status === 'fulfilled') {
        products.value = listing.value
        productId.value = ''
        baseline.value = ''
        await loadResult()
      } else {
        products.value = null
        resultError.value = asApiError(listing.reason)
      }
    } catch (caught) {
      error.value = asApiError(caught)
    } finally {
      loading.value = false
    }
  }

  /** 换一种目标货币：建立换算版本，不访问 Apple。 */
  async function convert(currency: string): Promise<void> {
    const id = taskId()
    await api.post<VersionView>(`/tasks/${id}/conversions`, { target_currency: currency })
    products.value = await api.get<ProductsView>(`/tasks/${id}/products`)
    await loadResult()
  }

  /** 人工分组变了之后按新的分组重新归并，建立新的比价版本。 */
  async function recompare(): Promise<void> {
    const id = taskId()
    await api.post<VersionView>(`/tasks/${id}/recompare`)
    products.value = await api.get<ProductsView>(`/tasks/${id}/products`)
    await loadResult()
  }

  return {
    task,
    app,
    regions,
    products,
    comparison,
    matrix,
    unmatched,
    mappings,
    rates,
    productId,
    baseline,
    loading,
    resultLoading,
    error,
    resultError,
    appId,
    targetCurrency,
    resultVersion,
    hasResult,
    validCount,
    load,
    loadResult,
    convert,
    recompare,
  }
}
