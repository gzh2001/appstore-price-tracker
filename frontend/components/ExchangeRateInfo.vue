<template>
  <section class="card rates" aria-labelledby="rates-title">
    <h2 id="rates-title" class="card__title">汇率信息</h2>
    <template v-if="exchange">
      <p class="rates__meta">
        汇率来源 {{ exchange.provider }} · 获取时间
        <span class="number">{{ formatTime(exchange.fetched_at) }}</span>
        · 方向：1 {{ exchange.target_currency }} 等于若干该货币
      </p>
      <p v-if="exchange.error" class="rates__error" role="alert">汇率获取失败：{{ exchange.error }}</p>
      <p v-if="exchange.stale" class="rates__warning" role="status">
        部分汇率已过期，折算价格仅供参考。
      </p>
      <p v-if="exchange.mixed_rate_dates" class="rates__warning" role="status">
        各币种的汇率日期不一致，折算价格不是同一时点的。
      </p>
    </template>
    <div v-if="rates" class="scroll-x">
      <el-table :data="rates.rates" size="small" row-key="currency">
        <el-table-column label="货币" width="100">
          <template #default="{ row }">
            <span>{{ (row as RateView).currency }}</span>
          </template>
        </el-table-column>
        <el-table-column label="汇率" min-width="140" align="right">
          <template #default="{ row }">
            <span class="number">{{ rateText(row as RateView) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="汇率日期" min-width="130" align="right">
          <template #default="{ row }">
            <span class="number">{{ (row as RateView).rate_date ?? '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" min-width="200">
          <template #default="{ row }">
            <span v-if="(row as RateView).missing_reason" class="rates__warning">
              没有汇率：{{ (row as RateView).missing_reason }}
            </span>
            <span v-else-if="(row as RateView).stale" class="rates__warning">已过期</span>
            <span v-else>最新</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <p class="hint">数据范围说明：只比较公开页面展示的内购标价；标价不等于实际支付成本。</p>
  </section>
</template>

<script setup lang="ts">
import type { ExchangeRatesView, ExchangeView, RateView } from '~/types/api'
import { formatAmount, formatTime } from '~/utils/format'

defineProps<{
  /** 比价结果里带的汇率概况（来源、是否过期、日期是否一致）。 */
  exchange: ExchangeView | null
  /** 各币种的汇率与日期；取不到时是 null。 */
  rates: ExchangeRatesView | null
}>()

function rateText(rate: RateView): string {
  return rate.rate === null ? '—' : formatAmount(rate.rate, rate.currency)
}
</script>

<style scoped>
.rates__meta {
  margin: 0 0 var(--space-2);
}

.rates__warning {
  color: var(--color-warning);
  margin: var(--space-1) 0;
}

.rates__error {
  color: var(--color-danger);
  margin: var(--space-1) 0;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: var(--space-2) 0 0;
}
</style>
