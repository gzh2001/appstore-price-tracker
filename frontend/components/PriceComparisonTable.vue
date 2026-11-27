<template>
  <section class="card prices-table" aria-labelledby="table-title">
    <div class="prices-table__head">
      <h2 id="table-title" class="card__title">价格明细</h2>
      <div class="prices-table__filters">
        <el-input
          v-model="search"
          class="prices-table__search"
          clearable
          placeholder="搜索地区的中文名、英文名或代码"
          aria-label="搜索地区"
        />
        <el-select v-model="filter" class="prices-table__filter" aria-label="按数据状态筛选">
          <el-option v-for="option in FILTERS" :key="option.value" :label="option.label" :value="option.value" />
        </el-select>
        <el-radio-group v-model="order" class="prices-table__order" aria-label="折算价格的排序" size="small">
          <el-radio-button value="asc">价格升序</el-radio-button>
          <el-radio-button value="desc">价格降序</el-radio-button>
        </el-radio-group>
      </div>
    </div>
    <p class="hint">
      点击折算价格可以复制；展开一行查看匹配依据与地区详情。不可比的地区排在末尾，不会被隐藏。
    </p>
    <p v-if="rows.length === 0" class="muted">{{ items.length === 0 ? '还没有条目。' : '没有符合条件的地区。' }}</p>
    <div v-else class="scroll-x">
      <el-table :data="pageRows" size="small" row-key="country_code">
        <el-table-column type="expand" width="40">
          <template #default="{ row }">
            <dl class="prices-table__detail">
              <template v-for="entry in detail(asItem(row))" :key="entry.label">
                <dt>{{ entry.label }}</dt>
                <dd>{{ entry.value }}</dd>
              </template>
            </dl>
          </template>
        </el-table-column>
        <el-table-column v-for="column in columns" :key="column.key" v-bind="column.props">
          <template #default="{ row }">
            <span v-if="column.key === 'region'">{{ regionName(asItem(row).country_code) }}</span>
            <span v-else-if="column.key === 'name'">{{ asItem(row).local_name ?? '—' }}</span>
            <span v-else-if="column.key === 'local'" class="number">{{ localPrice(asItem(row)) }}</span>
            <span v-else-if="column.key === 'currency'">{{ asItem(row).currency ?? '—' }}</span>
            <button
              v-else-if="column.key === 'converted' && asItem(row).converted_price !== null"
              class="prices-table__copy number"
              type="button"
              :title="`复制 ${asItem(row).converted_price}`"
              :aria-label="`复制 ${asItem(row).country_code} 的折算价格`"
              @click="copy(asItem(row))"
            >
              {{ formatAmount(asItem(row).converted_price, targetCurrency) }}
            </button>
            <span v-else-if="column.key === 'converted'" class="number">—</span>
            <span v-else-if="column.key === 'aboveMin'" class="number">{{ percent(asItem(row).above_min_percent) }}</span>
            <span v-else-if="column.key === 'baseline'" class="number">
              {{ percent(asItem(row).saving_vs_baseline_percent) }}
            </span>
            <span v-else-if="column.key === 'match'">{{ matchMethod(asItem(row).match_method) }}</span>
            <template v-else-if="column.key === 'status'">
              <StatusTag kind="price" :status="asItem(row).price_status" />
              <span v-if="asItem(row).notes.length" class="muted prices-table__note">
                {{ asItem(row).notes.join('；') }}
              </span>
            </template>
            <span v-else-if="column.key === 'collectedAt'" class="number">{{ formatTime(asItem(row).collected_at) }}</span>
            <a
              v-else-if="column.key === 'source' && asItem(row).source_url"
              :href="asItem(row).source_url!"
              target="_blank"
              rel="noopener noreferrer"
            >
              Apple 页面
            </a>
            <span v-else-if="column.key === 'source'">—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <p v-if="copied" class="hint" aria-live="polite">已复制 {{ copied }}</p>
    <el-pagination
      v-if="rows.length > pageSize"
      class="prices-table__pager"
      layout="prev, pager, next, total, sizes"
      :total="rows.length"
      :page-sizes="[20, 50, 100]"
      v-model:current-page="page"
      v-model:page-size="pageSize"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import type { ComparisonItem, RegionView, StorefrontView } from '~/types/api'
import { formatAmount, formatTime } from '~/utils/format'
import { matchMethod } from '~/utils/labels'
import { sortByDecimal } from '~/utils/decimal'

export type PriceFilter = 'all' | 'VALID' | 'APP_UNAVAILABLE' | 'NOT_LISTED' | 'FAILED'

/** 与导出接口的筛选条件对应：选了什么，导出就带什么。 */
export interface TableSelection {
  search: string
  filter: PriceFilter
}

const FILTERS: readonly { value: PriceFilter; label: string }[] = [
  { value: 'all', label: '全部地区' },
  { value: 'VALID', label: '仅有效价格' },
  { value: 'APP_UNAVAILABLE', label: '应用不可用' },
  { value: 'NOT_LISTED', label: '商品未展示' },
  { value: 'FAILED', label: '查询异常' },
]

/** 各筛选对应的条目状态。 */
const MATCHING: Record<PriceFilter, readonly string[]> = {
  all: [],
  VALID: ['VALID'],
  APP_UNAVAILABLE: ['APP_UNAVAILABLE'],
  NOT_LISTED: ['PRODUCT_NOT_LISTED', 'PRODUCT_UNAVAILABLE', 'NO_IAP'],
  FAILED: ['FETCH_FAILED', 'PARSE_ERROR'],
}

/** 交给 el-table-column 的属性。 */
type ColumnProps = {
  label: string
  /** 固定宽度，不随表格拉伸。 */
  width?: number
  /** 最小宽度，表格有富余时按比例摊开。 */
  minWidth?: number
  align?: 'right'
  /** 固定在左侧，横向滚动时一直看得见。 */
  fixed?: boolean
}

/** 表格里的一列：key 用来认出它（单元格按 key 决定显示什么），props 交给 el-table-column。 */
type ShownColumn = { key: string; props: ColumnProps }

/** 一列的定义：桌面上的宽度，以及它在手机上的次序与宽度。 */
type Column = {
  key: string
  label: string
  width: number
  /** 为真时 width 是最小宽度；否则是固定宽度。 */
  grow?: boolean
  align?: 'right'
  /** 不写的列在手机上不显示。 */
  phone?: { order: number; width: number }
}

/**
 * 明细表的列（需求文档 §6.5）。手机上只留最常用的几列，并把折算价格排到地区旁边；
 * 没显示的内容展开一行都能看到，导出的列不受影响。
 */
const COLUMNS: readonly Column[] = [
  { key: 'region', label: '地区', width: 150, grow: true, phone: { order: 0, width: 124 } },
  { key: 'name', label: '商品名称', width: 170, grow: true, phone: { order: 4, width: 140 } },
  { key: 'local', label: '本地价格', width: 170, grow: true, align: 'right', phone: { order: 2, width: 130 } },
  { key: 'currency', label: '货币', width: 84 },
  { key: 'converted', label: '折算价格', width: 160, grow: true, align: 'right', phone: { order: 1, width: 150 } },
  { key: 'aboveMin', label: '较最低价', width: 104, align: 'right' },
  { key: 'baseline', label: '较基准地区', width: 112, align: 'right' },
  { key: 'match', label: '匹配状态', width: 100 },
  { key: 'status', label: '数据状态', width: 150, grow: true, phone: { order: 3, width: 130 } },
  { key: 'collectedAt', label: '采集时间', width: 150, grow: true },
  { key: 'source', label: '来源', width: 96, phone: { order: 5, width: 96 } },
]

function toShown(column: Column, width: number): ShownColumn {
  const size = column.grow ? { minWidth: width } : { width }
  return {
    key: column.key,
    props: {
      label: column.label,
      ...size,
      align: column.align,
      // 地区列固定在左侧（需求文档 §6.5），手机上更是要靠它认行
      fixed: column.key === 'region',
    },
  }
}

const props = withDefaults(
  defineProps<{
    items: ComparisonItem[]
    targetCurrency: string
    storefronts: StorefrontView[]
    /** 任务的地区记录，展开行里用来说明判定原因与检查时间。 */
    regions: RegionView[]
    /** 标准商品的名称（匹配依据里用）。 */
    productName: string
    /** 复制到剪贴板的办法；默认用浏览器剪贴板。 */
    copyText?: (text: string) => Promise<void>
  }>(),
  {
    copyText: (text: string) => navigator.clipboard.writeText(text),
  }
)

const emit = defineEmits<{ 'update:selection': [selection: TableSelection] }>()

const narrow = useNarrowScreen()

const columns = computed<ShownColumn[]>(() => {
  if (!narrow.value) {
    return COLUMNS.map((column) => toShown(column, column.width))
  }
  const onPhone = COLUMNS.filter(
    (column): column is Column & { phone: { order: number; width: number } } => column.phone !== undefined
  )
  return onPhone
    .sort((a, b) => a.phone.order - b.phone.order)
    .map((column) => toShown(column, column.phone.width))
})

/** 表格行在插槽里没有类型，按条目来读。 */
const asItem = (row: unknown): ComparisonItem => row as ComparisonItem

const search = ref('')
const filter = ref<PriceFilter>('all')
const order = ref<'asc' | 'desc'>('asc')
const page = ref(1)
const pageSize = ref(20)
const copied = ref<string | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | null = null

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))
const records = computed(() => new Map(props.regions.map((item) => [item.country_code, item])))

function regionName(code: string): string {
  return `${names.value.get(code) ?? code} ${code.toUpperCase()}`
}

function matchesSearch(item: ComparisonItem): boolean {
  const needle = search.value.trim().toLowerCase()
  if (needle === '') {
    return true
  }
  const storefront = props.storefronts.find((entry) => entry.country_code === item.country_code)
  return (
    item.country_code.includes(needle) ||
    Boolean(storefront?.name_zh.includes(needle)) ||
    Boolean(storefront?.name_en.toLowerCase().includes(needle))
  )
}

/** 筛选后的全部条目：有折算价的按十进制比较排在前面，其余保持接口给的先后排在后面。 */
const rows = computed(() => {
  const wanted = MATCHING[filter.value]
  const kept = props.items.filter(
    (item) => matchesSearch(item) && (wanted.length === 0 || wanted.includes(item.price_status))
  )
  return sortByDecimal(kept, (item) => item.converted_price, order.value)
})

const pageRows = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return rows.value.slice(start, start + pageSize.value)
})

watch([search, filter, order, pageSize], () => {
  page.value = 1
})

watch([search, filter], () => {
  emit('update:selection', { search: search.value, filter: filter.value })
})

/** 应用不可用在价格一栏里直接说明，不留下一个空格子（AC-35）。 */
function localPrice(item: ComparisonItem): string {
  if (item.price_status === 'APP_UNAVAILABLE') {
    return '— 应用未上架/不可用'
  }
  return item.raw_price ?? '—'
}

function percent(value: string | null): string {
  return value === null ? '—' : `${value}%`
}

async function copy(item: ComparisonItem): Promise<void> {
  await props.copyText(item.converted_price as string)
  copied.value = `${formatAmount(item.converted_price, props.targetCurrency)}（${regionName(item.country_code)}）`
  if (copiedTimer !== null) {
    clearTimeout(copiedTimer)
  }
  copiedTimer = setTimeout(() => {
    copied.value = null
  }, 2000)
}

/** 展开后的详情：匹配依据、地区记录与接口给的提示。 */
function detail(item: ComparisonItem): { label: string; value: string }[] {
  const record = records.value.get(item.country_code)
  return [
    { label: '标准名', value: props.productName },
    { label: '匹配方式', value: matchMethod(item.match_method) },
    { label: '本地名称', value: item.local_name ?? '—' },
    { label: '本地金额', value: formatAmount(item.amount, item.currency) },
    { label: '折算价格', value: formatAmount(item.converted_price, props.targetCurrency) },
    { label: '汇率', value: item.fx_rate === null ? '未使用汇率（与目标货币相同）' : `1 ${props.targetCurrency} = ${item.fx_rate} ${item.currency}` },
    { label: '汇率日期', value: item.fx_date ?? '—' },
    { label: '判定原因', value: record?.availability_reason ?? '—' },
    { label: '检查时间', value: formatTime(record?.checked_at ?? item.collected_at) },
    { label: '来源', value: item.source_url ?? '—' },
    { label: '提示', value: item.notes.length ? item.notes.join('；') : '—' },
  ].filter((entry) => entry.value !== '—' || ['判定原因', '提示'].includes(entry.label))
}

defineExpose({ rows, localPrice, percent, detail, search, filter, order, page, pageSize })
</script>

<style scoped>
.prices-table__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-2);
}

.prices-table__head .card__title {
  margin-bottom: 0;
}

.prices-table__filters {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  min-width: 0;
  flex: 1 1 420px;
}

.prices-table__search {
  flex: 1 1 200px;
  min-width: 0;
}

.prices-table__filter {
  width: 140px;
}

.prices-table__copy {
  border: 0;
  background: none;
  padding: 0;
  color: var(--color-primary);
  font: inherit;
  cursor: pointer;
  text-decoration: underline dotted;
}

.prices-table__note {
  display: block;
  font-size: 12px;
}

.prices-table__detail {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--space-1) var(--space-4);
  margin: 0;
  padding: var(--space-2) var(--space-4);
  font-size: 13px;
}

.prices-table__detail dt {
  color: var(--color-muted);
}

.prices-table__detail dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.prices-table__pager {
  margin-top: var(--space-3);
  overflow-x: auto;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: var(--space-1) 0;
}
</style>
