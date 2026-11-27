<template>
  <div>
    <section v-if="data.error.value" class="card" role="alert">
      <h1 class="card__title">{{ data.error.value.status === 404 ? '任务不存在' : '结果取不到' }}</h1>
      <p>{{ describeError(data.error.value) }}</p>
      <NuxtLink to="/">返回查询页</NuxtLink>
    </section>

    <el-skeleton v-else-if="data.loading.value" :rows="8" animated class="card" />

    <template v-else-if="data.task.value">
      <p v-if="unfinished" class="card results__temporary" role="status">
        临时视图：任务还没有结束，地区与价格会继续变化。
        <NuxtLink :to="progressPath">查看进度</NuxtLink>
      </p>
      <p v-if="notice" class="card results__notice" role="status">{{ notice }}</p>

      <AppSummary
        :task="data.task.value"
        :app="data.app.value"
        :regions="data.regions.value"
        :valid-count="data.validCount.value"
        :abnormal-count="abnormalCount"
        :target-currency="data.targetCurrency.value"
        :collected-at="collectedAt"
        @refresh="refreshPrices"
        @export="doExport"
        @show-abnormal="view = 'unmatched'"
      />

      <section v-if="!data.hasResult.value" class="card results__empty" role="status" aria-labelledby="empty-title">
        <h2 id="empty-title" class="card__title">{{ emptyTitle }}</h2>
        <p>{{ emptyText }}</p>
        <div class="actions">
          <NuxtLink class="el-button el-button--primary" to="/">重新选择地区</NuxtLink>
          <el-button v-if="recheckable" :loading="busy === 'recheck'" @click="recheck">重新检查不可用地区</el-button>
          <el-button v-if="retryable" :loading="busy === 'retry'" @click="retry">重试失败地区</el-button>
        </div>
        <p v-if="actionError" class="results__error" role="alert">{{ describeError(actionError) }}</p>
        <RegionStatusTable :regions="data.regions.value" :storefronts="catalog.storefronts.value" />
      </section>

      <template v-else>
        <section class="card controls" aria-label="比价条件">
          <div class="controls__row">
            <div class="controls__field">
              <span class="controls__label" id="product-label">商品</span>
              <ProductSelector
                v-if="data.products.value"
                v-model="data.productId.value"
                :products="data.products.value.products"
                aria-labelledby="product-label"
              />
            </div>
            <div class="controls__field">
              <span class="controls__label" id="results-currency-label">目标货币</span>
              <CurrencySelector
                :model-value="data.targetCurrency.value"
                :currencies="catalog.currencies.value?.currencies ?? []"
                :disabled="converting"
                aria-labelledby="results-currency-label"
                @update:model-value="convert"
              />
            </div>
            <div class="controls__field">
              <label v-if="baselineId" class="controls__label" :for="baselineId">基准地区</label>
              <el-select
                :id="baselineId"
                v-model="data.baseline.value"
                class="controls__baseline"
                clearable
                placeholder="不比较"
              >
                <el-option
                  v-for="code in data.task.value.requested_regions"
                  :key="code"
                  :label="regionName(code)"
                  :value="code"
                />
              </el-select>
            </div>
          </div>
          <el-tabs v-model="view" class="controls__tabs">
            <el-tab-pane label="单商品比价" name="comparison" />
            <el-tab-pane label="地区矩阵" name="matrix" />
            <el-tab-pane :label="`未匹配商品${unmatchedCount ? `（${unmatchedCount}）` : ''}`" name="unmatched" />
          </el-tabs>
        </section>

        <p v-if="actionError" class="results__error" role="alert">{{ describeError(actionError) }}</p>
        <el-skeleton v-if="data.resultLoading.value && data.comparison.value === null" :rows="6" animated class="card" />
        <div v-else-if="data.resultError.value" class="card" role="alert">
          <p>比价结果取不到：{{ describeError(data.resultError.value) }}</p>
          <el-button size="small" @click="data.loadResult">重试</el-button>
        </div>

        <template v-else-if="data.comparison.value && data.matrix.value">
          <template v-if="view === 'comparison'">
            <PriceSummary
              :summary="data.comparison.value.summary"
              :items="data.comparison.value.items"
              :target-currency="data.targetCurrency.value"
              :storefronts="catalog.storefronts.value"
            />
            <PriceBarChart
              v-if="data.validCount.value > 0"
              :items="data.comparison.value.items"
              :target-currency="data.targetCurrency.value"
              :storefronts="catalog.storefronts.value"
            />
            <PriceComparisonTable
              :items="data.comparison.value.items"
              :target-currency="data.targetCurrency.value"
              :storefronts="catalog.storefronts.value"
              :regions="data.regions.value"
              :product-name="data.comparison.value.product.name"
              @update:selection="selection = $event"
            />
            <ExchangeRateInfo :exchange="data.comparison.value.exchange" :rates="data.rates.value" />
          </template>

          <PriceMatrix
            v-else-if="view === 'matrix'"
            :matrix="data.matrix.value"
            :storefronts="catalog.storefronts.value"
          />

          <UnmatchedProducts
            v-else
            :items="data.unmatched.value?.items ?? []"
            :products="data.products.value?.products ?? []"
            :regions="data.regions.value"
            :mappings="data.mappings.value"
            :app-id="data.appId.value"
            :storefronts="catalog.storefronts.value"
            :busy="busy"
            @retry="retry"
            @recheck="recheck"
            @grouped="afterGrouping"
          />
        </template>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'

import type { TaskCreated, TaskView } from '~/types/api'
import { asApiError, describeError, type ApiError } from '~/utils/api'
import type { TableSelection } from '~/components/PriceComparisonTable.vue'
import { useTasksStore } from '~/stores/tasks'
import { UNFINISHED_TASK_STATUSES } from '~/utils/labels'

// 换一个任务就是换一个页面
definePageMeta({ key: (route) => route.fullPath })

const route = useRoute()
const router = useRouter()
const api = useApiClient()
const tasks = useTasksStore()
const catalog = useCatalog()

const taskId = computed(() => String(route.params.taskId ?? ''))
const data = useComparison(() => taskId.value)
const view = ref<'comparison' | 'matrix' | 'unmatched'>(
  route.query.view === 'matrix' || route.query.view === 'unmatched' ? route.query.view : 'comparison'
)
const selection = ref<TableSelection>({ search: '', filter: 'all' })
const notice = ref<string | null>(null)
const actionError = ref<ApiError | null>(null)
const busy = ref<'retry' | 'recheck' | null>(null)
const converting = ref(false)
const baselineId = 'baseline-region'

useHead({ title: () => `比价结果 ${taskId.value} · App Store 内购价格查询与比价` })

const progressPath = computed(() => `/tasks/${taskId.value}`)
const unfinished = computed(
  () => data.task.value !== null && UNFINISHED_TASK_STATUSES.includes(data.task.value.status)
)
const recheckable = computed(() => data.regions.value.some((item) => item.status === 'UNAVAILABLE'))
const retryable = computed(() => data.regions.value.some((item) => item.retryable))
const unmatchedCount = computed(() => data.unmatched.value?.items.length ?? 0)
const collectedAt = computed(() =>
  (data.comparison.value?.items ?? []).map((item) => item.collected_at)
)

/** 当前商品里没有有效价格的地区数：概览里的“查看异常地区”。 */
const abnormalCount = computed(() => {
  const scope = data.comparison.value?.scope
  if (!scope) {
    return 0
  }
  return scope.requested_regions - scope.comparable_regions
})

const storefronts = computed(() => catalog.storefronts.value)

function regionName(code: string): string {
  const storefront = storefronts.value.find((item) => item.country_code === code)
  return `${storefront?.name_zh ?? code} ${code.toUpperCase()}`
}

/** 没有可比的结果时说明具体原因（需求文档 §6.5）。 */
const emptyState = computed((): { title: string; text: string } => {
  const task = data.task.value
  if (task?.result_status === 'NO_COMPARABLE_PRICES') {
    return {
      title: '所选地区均未发现可用应用（已确认不可用）',
      text: '全部地区都确认不可用，没有有效价格。下面保留了地区清单；可以重新选择地区、重新检查不可用地区，或返回查询页。',
    }
  }
  if (task && UNFINISHED_TASK_STATUSES.includes(task.status)) {
    return {
      title: '还没有可比的结果',
      text: '任务还没有结束。等它结束后再看比价结果，或者先看进度。',
    }
  }
  const counts = [
    ['failed', '个地区抓取失败'],
    ['unavailable', '个地区应用不可用'],
    ['availability_unknown', '个地区可用性待确认'],
    ['no_iap', '个地区明确没有内购'],
    ['not_listed', '个地区未展示内购'],
  ] as const
  const parts = counts
    .filter(([key]) => (data.task.value?.progress[key] ?? 0) > 0)
    .map(([key, label]) => `${data.task.value?.progress[key]} ${label}`)
  return {
    title: '没有有效价格',
    text: parts.length ? `${parts.join('，')}。可以重试失败的地区，或返回查询页重新选择。` : '没有拿到任何价格。可以返回查询页重新选择地区。',
  }
})

const emptyTitle = computed(() => emptyState.value.title)
const emptyText = computed(() => emptyState.value.text)

/** 任务没结束时盯着它，结束后把结果换成最终的。 */
const polling = useTaskPolling(
  async () => {
    const detail = await api.get<TaskView>(`/tasks/${taskId.value}`)
    if (!UNFINISHED_TASK_STATUSES.includes(detail.status)) {
      await data.load()
    }
  },
  () => !unfinished.value
)

async function confirm(text: string, title: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(text, title, { confirmButtonText: '确定', cancelButtonText: '取消' })
    return true
  } catch {
    return false
  }
}

/** 刷新价格：同一应用、地区与目标货币，强制刷新的新任务。 */
async function refreshPrices(): Promise<void> {
  const task = data.task.value
  if (task === null || !(await confirm('会用同样的地区与目标货币新建一个查询任务，跳过缓存重新抓取。', '刷新价格'))) {
    return
  }
  actionError.value = null
  try {
    const created = await api.post<TaskCreated>('/tasks', {
      app: task.app_id,
      region_mode: 'selected',
      regions: task.requested_regions,
      target_currency: data.targetCurrency.value,
      force_refresh: true,
    })
    tasks.remember(created.task_id)
    await navigateTo(`/tasks/${created.task_id}`)
  } catch (caught) {
    actionError.value = asApiError(caught)
  }
}

async function convert(currency: string): Promise<void> {
  if (converting.value || currency === data.targetCurrency.value) {
    return
  }
  converting.value = true
  notice.value = null
  try {
    await data.convert(currency)
    notice.value = `已按 ${currency} 换算：地区与本地价格不变，没有重新抓取。`
  } catch (caught) {
    actionError.value = asApiError(caught)
  } finally {
    converting.value = false
  }
}

async function afterGrouping(): Promise<void> {
  busy.value = null
  try {
    await data.recompare()
    notice.value = '已按新的人工分组重新归并，比价结果随之更新；原来的结果版本仍然保留。'
  } catch (caught) {
    actionError.value = asApiError(caught)
  }
}

async function resubmit(kind: 'retry' | 'recheck'): Promise<void> {
  const question = kind === 'retry' ? '只为失败的地区新建一个任务，原任务保留。' : '跳过缓存，重新确认不可用的地区；原任务保留。'
  const title = kind === 'retry' ? '重试失败地区' : '重新检查不可用地区'
  if (busy.value !== null || !(await confirm(question, title))) {
    return
  }
  busy.value = kind
  actionError.value = null
  try {
    const created = await api.post<TaskView>(`/tasks/${taskId.value}/${kind}`)
    tasks.remember(created.task_id)
    await navigateTo(`/tasks/${created.task_id}`)
  } catch (caught) {
    actionError.value = asApiError(caught)
  } finally {
    busy.value = null
  }
}

const retry = () => resubmit('retry')
const recheck = () => resubmit('recheck')

/** 导出范围：当前的结果版本、当前视图的商品，加上明细表里的筛选。 */
function exportQuery(format: 'json' | 'csv') {
  const query: Record<string, string | boolean | undefined> = {
    format,
    result_version: data.resultVersion.value ?? undefined,
    baseline_region: data.baseline.value || undefined,
  }
  if (view.value === 'comparison') {
    query.product_id = data.productId.value
    const { search, filter } = selection.value
    const needle = search.trim().toLowerCase()
    if (needle !== '') {
      query.regions = storefronts.value
        .filter(
          (item) =>
            item.country_code.includes(needle) ||
            item.name_zh.includes(needle) ||
            item.name_en.toLowerCase().includes(needle)
        )
        .map((item) => item.country_code)
        .join(',')
    }
    if (filter === 'VALID') {
      query.valid_only = true
    } else if (filter !== 'all') {
      query.price_status = filter === 'FAILED' ? 'FETCH_FAILED' : filter === 'NOT_LISTED' ? 'PRODUCT_NOT_LISTED' : filter
    }
  }
  return query
}

function describeScope(format: 'json' | 'csv'): string {
  // 没有比价结果（全部不可用）时导出的是地区执行清单，按“全部商品”的口径说
  const what =
    view.value === 'comparison' && data.comparison.value
      ? `商品「${data.comparison.value.product.name}」的地区价格`
      : view.value === 'matrix'
        ? '全部商品的地区价格'
        : '全部商品的地区价格与未匹配商品'
  const filter =
    selection.value.filter === 'all' && selection.value.search.trim() === ''
      ? `全部 ${data.task.value?.total_regions ?? 0} 个请求地区`
      : '明细表里当前筛选出的地区'
  return `${what}（${format.toUpperCase()}），目标货币 ${data.targetCurrency.value}，范围：${view.value === 'comparison' ? filter : `全部 ${data.task.value?.total_regions ?? 0} 个请求地区`}`
}

/** 导出前说明范围；文件由服务端的导出接口直接生成。 */
async function doExport(format: 'json' | 'csv'): Promise<void> {
  if (!(await confirm(`将导出${describeScope(format)}。`, '确认导出的范围'))) {
    return
  }
  const url = api.download(`/tasks/${taskId.value}/export`, exportQuery(format))
  const link = document.createElement('a')
  link.href = url
  link.rel = 'noopener'
  link.download = ''
  document.body.appendChild(link)
  link.click()
  link.remove()
}

onMounted(async () => {
  tasks.remember(taskId.value)
  void catalog.load()
  await data.load()
  if (unfinished.value) {
    polling.start()
  }
})

// 视图切换记在地址里，刷新或分享后还停在同一个视图
watch(view, (next) => {
  void router.replace({ query: { ...route.query, view: next === 'comparison' ? undefined : next } })
})

defineExpose({
  refreshPrices,
  convert,
  afterGrouping,
  doExport,
  exportQuery,
  describeScope,
  retry,
  recheck,
  data,
  view,
})
</script>

<style scoped>
.results__temporary,
.results__notice {
  border-left: 4px solid var(--color-warning);
}

.results__notice {
  border-left-color: var(--color-success);
}

.results__empty .card__title {
  margin-bottom: var(--space-2);
}

.results__empty .actions {
  margin: var(--space-3) 0;
}

.controls__row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}

.controls__field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  flex: 1 1 200px;
  min-width: 0;
}

.controls__field :deep(.el-select) {
  width: 100%;
}

.controls__baseline {
  width: 100%;
}

.controls__label {
  font-weight: 600;
}

.controls__tabs :deep(.el-tabs__header) {
  margin-bottom: 0;
}

.controls__tabs :deep(.el-tabs__nav-wrap) {
  overflow-x: auto;
}

.controls__tabs :deep(.el-tabs__nav-scroll) {
  overflow: visible;
}

.results__error {
  color: var(--color-danger);
  margin: var(--space-2) 0;
}
</style>
