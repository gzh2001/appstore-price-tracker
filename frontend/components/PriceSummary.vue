<template>
  <section v-if="summary && summary.min_price !== null" class="prices" aria-label="价格概览">
    <div class="prices__card">
      <p class="prices__label">最低折算价格</p>
      <p class="prices__value number">{{ formatAmount(summary.min_price, targetCurrency) }}</p>
      <p class="prices__regions">
        <span v-for="region in summary.min_regions" :key="region" class="prices__region">
          {{ regionName(region) }}
        </span>
      </p>
      <p v-if="summary.min_regions.length > 1" class="hint">并列最低价</p>
    </div>

    <div class="prices__card">
      <p class="prices__label">最高折算价格</p>
      <p class="prices__value number">{{ formatAmount(summary.max_price, targetCurrency) }}</p>
      <p class="prices__regions">
        <span v-for="region in summary.max_regions" :key="region" class="prices__region">
          {{ regionName(region) }}
        </span>
      </p>
    </div>

    <div class="prices__card">
      <p class="prices__label">价差</p>
      <p class="prices__value number">{{ formatAmount(summary.spread, targetCurrency) }}</p>
      <p class="hint">最高与最低之间</p>
    </div>

    <div class="prices__card">
      <p class="prices__label">相较基准地区</p>
      <template v-if="baselineText !== null">
        <p class="prices__value" :class="{ 'prices__value--saving': baselineTone === 'saving' }">
          {{ baselineText }}
        </p>
        <p class="hint">{{ baselineHint }}</p>
      </template>
      <p v-else class="prices__value prices__value--muted">{{ baselineHint }}</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'

import type { ComparisonItem, StorefrontView, Summary } from '~/types/api'
import { compareDecimal } from '~/utils/decimal'
import { formatAmount } from '~/utils/format'

const props = defineProps<{
  summary: Summary | null
  /** 当前商品的全部条目，用来找最低价地区相对基准的差价。 */
  items: ComparisonItem[]
  targetCurrency: string
  storefronts: StorefrontView[]
}>()

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

function regionName(code: string): string {
  return `${names.value.get(code) ?? code} ${code.toUpperCase()}`
}

/**
 * 最低价地区与基准地区的比较。差价直接取接口给这个地区的 `saving_vs_baseline_percent`，
 * 这里只决定怎么说，不做算术。
 */
const baseline = computed((): { text: string; hint: string; tone: 'saving' | 'paying' | 'same' } | null => {
  const lowest = props.items.find((item) => item.is_lowest && item.price_status === 'VALID')
  const saving = lowest?.saving_vs_baseline_percent ?? null
  if (saving === null) {
    return null
  }
  const base = regionName(props.summary?.baseline_region ?? '')
  // 接口给的百分比：正数表示比基准便宜，负数表示更贵
  if (compareDecimal(saving, '0') > 0) {
    return { text: `便宜 ${saving}%`, hint: `最低价地区比基准地区 ${base}`, tone: 'saving' }
  }
  if (compareDecimal(saving, '0') === 0) {
    return { text: '相同', hint: `最低价地区就是基准地区 ${base}`, tone: 'same' }
  }
  return { text: `贵 ${saving.slice(1)}%`, hint: `最低价地区比基准地区 ${base}`, tone: 'paying' }
})

const baselineText = computed(() => baseline.value?.text ?? null)
const baselineTone = computed(() => baseline.value?.tone ?? 'same')
const baselineHint = computed(() => {
  if (baseline.value) {
    return baseline.value.hint
  }
  if (props.summary?.baseline_note) {
    return props.summary.baseline_note // 例如“基准地区不可用，无法计算差价”
  }
  const valid = props.items.filter((item) => item.price_status === 'VALID').length
  if (valid <= 1) {
    return '只有一个有效地区，不可比较'
  }
  return props.summary?.baseline_region ? '不可比较' : '未选择基准地区'
})
</script>

<style scoped>
.prices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}

.prices__card {
  background: var(--color-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  padding: var(--space-4);
  min-width: 0;
}

.prices__label {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0;
}

.prices__value {
  font-size: 26px;
  font-weight: 600;
  margin: var(--space-1) 0;
  overflow-wrap: anywhere;
}

.prices__value--saving {
  color: var(--color-success);
}

.prices__value--muted {
  color: var(--color-muted);
  font-size: 18px;
}

.prices__regions {
  margin: 0;
}

.prices__region {
  color: var(--color-success);
  font-weight: 600;
}

.prices__region + .prices__region {
  margin-left: var(--space-2);
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0;
}
</style>
