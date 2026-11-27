<template>
  <section class="card matrix" aria-labelledby="matrix-title">
    <div class="matrix__head">
      <h2 id="matrix-title" class="card__title">地区 × 商品价格矩阵</h2>
      <div class="matrix__tools">
        <el-radio-group v-model="mode" aria-label="显示哪种价格" size="small">
          <el-radio-button value="converted">折算价格</el-radio-button>
          <el-radio-button value="local">本地价格</el-radio-button>
        </el-radio-group>
        <el-input v-model="search" class="matrix__search" clearable placeholder="筛选地区" aria-label="筛选地区" />
        <el-select
          v-model="chosen"
          class="matrix__columns"
          multiple
          collapse-tags
          placeholder="选择商品列"
          aria-label="选择商品列"
        >
          <el-option v-for="column in matrix.columns" :key="column.id" :label="column.name" :value="column.id" />
        </el-select>
      </div>
    </div>
    <p class="hint">每一列各自标出自己的最低价（文字“最低”）；不同商品的价格不互相排名，也不相加。点击单元格看详情。</p>
    <p v-if="rows.length === 0" class="muted">没有符合条件的地区。</p>
    <div v-else class="scroll-x">
      <el-table :data="rows" size="small" row-key="country_code" @cell-click="pick">
        <el-table-column label="地区" min-width="150" fixed>
          <template #default="{ row }">
            <span>{{ regionName((row as MatrixRow).country_code) }}</span>
            <p v-if="(row as MatrixRow).region_status === 'UNAVAILABLE'" class="matrix__unavailable">
              应用未上架/不可用
            </p>
          </template>
        </el-table-column>
        <el-table-column
          v-for="column in visibleColumns"
          :key="column.id"
          :label="column.name"
          :prop="column.id"
          min-width="160"
          align="right"
        >
          <template #default="{ row }">
            <span v-if="priceOf(cell(row as MatrixRow, column.id)) !== null" class="number">
              {{ priceOf(cell(row as MatrixRow, column.id)) }}
            </span>
            <span v-else class="muted">— {{ priceStatus(cell(row as MatrixRow, column.id).price_status).text }}</span>
            <el-tag
              v-if="cell(row as MatrixRow, column.id).is_lowest"
              class="matrix__lowest"
              size="small"
              type="success"
              effect="plain"
              disable-transitions
            >
              最低
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <p v-if="picked" class="matrix__detail" aria-live="polite">{{ picked }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

import type { MatrixCell, MatrixRow, MatrixView, StorefrontView } from '~/types/api'
import { formatAmount } from '~/utils/format'
import { priceStatus } from '~/utils/labels'

const props = defineProps<{
  matrix: MatrixView
  storefronts: StorefrontView[]
}>()

const mode = ref<'converted' | 'local'>('converted')
const search = ref('')
const chosen = ref<string[]>(props.matrix.columns.map((column) => column.id))
const picked = ref<string | null>(null)

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

function regionName(code: string): string {
  return `${names.value.get(code) ?? code} ${code.toUpperCase()}`
}

const visibleColumns = computed(() => props.matrix.columns.filter((column) => chosen.value.includes(column.id)))

const rows = computed(() => {
  const needle = search.value.trim().toLowerCase()
  if (needle === '') {
    return props.matrix.rows
  }
  return props.matrix.rows.filter((row) => {
    const storefront = props.storefronts.find((item) => item.country_code === row.country_code)
    return (
      row.country_code.includes(needle) ||
      Boolean(storefront?.name_zh.includes(needle)) ||
      Boolean(storefront?.name_en.toLowerCase().includes(needle))
    )
  })
})

function cell(row: MatrixRow, columnId: string): MatrixCell {
  const index = props.matrix.columns.findIndex((column) => column.id === columnId)
  return row.cells[index] ?? { price_status: 'UNKNOWN', local_name: null, raw_price: null, amount: null, currency: null, converted_price: null, is_lowest: false }
}

/** 折算价用接口的字符串；本地价用页面上的原始价格文本。没有价格就是 null。 */
function priceOf(value: MatrixCell): string | null {
  if (mode.value === 'local') {
    return value.raw_price
  }
  return value.converted_price === null ? null : formatAmount(value.converted_price, props.matrix.target_currency)
}

function pick(row: MatrixRow, column: { property?: string }): void {
  if (!column.property) {
    return
  }
  const value = cell(row, column.property)
  const product = props.matrix.columns.find((item) => item.id === column.property)
  const parts = [
    `${regionName(row.country_code)} · ${product?.name ?? column.property}`,
    `本地价格 ${value.raw_price ?? '—'}${value.currency ? `（${value.currency}）` : ''}`,
    `折算价格 ${formatAmount(value.converted_price, props.matrix.target_currency)}`,
    `状态 ${priceStatus(value.price_status).text}${value.is_lowest ? '（这一列的最低价）' : ''}`,
  ]
  picked.value = parts.join('；')
}

defineExpose({ rows, cell, priceOf, pick, mode, search, chosen })
</script>

<style scoped>
.matrix__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-2);
}

.matrix__head .card__title {
  margin-bottom: 0;
}

.matrix__tools {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  min-width: 0;
  flex: 1 1 420px;
}

.matrix__search {
  flex: 1 1 150px;
  min-width: 0;
}

.matrix__columns {
  flex: 1 1 180px;
  min-width: 0;
}

.matrix__unavailable {
  color: var(--color-muted);
  font-size: 12px;
  margin: 0;
}

.matrix__lowest {
  margin-left: var(--space-2);
}

.matrix__detail {
  margin: var(--space-3) 0 0;
  padding: var(--space-2) var(--space-3);
  background: var(--color-page);
  border-radius: var(--radius);
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: var(--space-1) 0;
}
</style>
