<template>
  <section class="card chart" aria-labelledby="chart-title">
    <div class="chart__head">
      <h2 id="chart-title" class="card__title">地区价格分布</h2>
      <span class="muted chart__count">
        展示 {{ shown.length }} / 共 {{ valid.length }} 个有效地区
      </span>
    </div>
    <p class="hint">
      横向柱状图，由低到高；悬浮查看原价、折算价、货币与实际汇率日期。没有折算价的地区不绘制。
    </p>
    <div class="chart__tools">
      <el-checkbox v-if="valid.length > LIMIT" v-model="all" aria-label="显示全部有效地区">
        显示全部有效地区
      </el-checkbox>
    </div>
    <div
      ref="element"
      class="chart__canvas"
      role="img"
      :aria-label="`价格最低的有效地区是${lowestLabel}`"
    />
  </section>
</template>

<script setup lang="ts">
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { ComparisonItem, StorefrontView } from '~/types/api'
import { sortByDecimal, toNumber } from '~/utils/decimal'

// 只引入横向柱状图用得到的模块
echarts.use([BarChart, GridComponent, TooltipComponent, SVGRenderer])

/** 默认展示最低的前 15 个（需求文档 §6.5：前 15～20 个）。 */
const LIMIT = 15

const props = defineProps<{
  items: ComparisonItem[]
  targetCurrency: string
  storefronts: StorefrontView[]
}>()

const element = ref<HTMLElement | null>(null)
const all = ref(false)
let chart: echarts.EChartsType | null = null
let observer: ResizeObserver | null = null

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

const valid = computed(() =>
  sortByDecimal(
    props.items.filter((item) => item.price_status === 'VALID' && item.converted_price !== null),
    (item) => item.converted_price
  )
)

const shown = computed(() => (all.value ? valid.value : valid.value.slice(0, LIMIT)))

function label(item: ComparisonItem): string {
  const name = names.value.get(item.country_code) ?? item.country_code
  return `${name} ${item.country_code.toUpperCase()}${item.is_lowest ? '（最低）' : ''}`
}

const lowestLabel = computed(() => (shown.value[0] ? label(shown.value[0]) : '—'))

function tooltipFormatter(params: unknown): string {
  const first = (params as { dataIndex: number }[])[0]
  const item = shown.value[first.dataIndex]
  if (!item) {
    return ''
  }
  const rate =
    item.fx_date === null
      ? '与目标货币相同，未使用汇率'
      : `汇率日期 ${item.fx_date}${item.notes.some((note) => note.includes('汇率已过期')) ? '（已过期）' : ''}`
  return [
    `<strong>${label(item)}</strong>`,
    `原价 ${item.raw_price ?? '—'}（${item.currency ?? '—'}）`,
    `折算 ${item.converted_price} ${props.targetCurrency}`,
    rate,
  ].join('<br/>')
}

function option(): echarts.EChartsCoreOption {
  return {
    animationDuration: 0,
    grid: { left: 8, right: 96, top: 8, bottom: 8, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: tooltipFormatter },
    xAxis: { type: 'value', show: false },
    yAxis: {
      type: 'category',
      inverse: true,
      data: shown.value.map(label),
      axisTick: { show: false },
      axisLabel: { fontSize: 12 },
    },
    series: [
      {
        type: 'bar',
        barMaxWidth: 22,
        // 柱长用数值画；先后次序已经由十进制比较定好，柱上的文字是接口给的字符串
        data: shown.value.map((item) => ({
          value: toNumber(item.converted_price as string),
          itemStyle: { color: item.is_lowest ? '#15803d' : '#2563eb' },
        })),
        label: {
          show: true,
          position: 'right',
          formatter: (params: { dataIndex: number }) =>
            `${shown.value[params.dataIndex].converted_price} ${props.targetCurrency}`,
        },
      },
    ],
  }
}

function render(): void {
  if (chart === null) {
    return
  }
  if (shown.value.length === 0) {
    chart.clear()
    return
  }
  // 条目数变化时图的高度跟着变，每根柱子留 30 像素
  if (element.value !== null) {
    element.value.style.height = `${Math.max(shown.value.length, 1) * 30 + 40}px`
  }
  chart.resize()
  chart.setOption(option(), true)
}

onMounted(async () => {
  await nextTick()
  if (element.value === null) {
    return
  }
  chart = echarts.init(element.value, undefined, { renderer: 'svg' })
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(element.value)
  render()
})

watch([shown, () => props.targetCurrency], render)

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})

defineExpose({ valid, shown, label })
</script>

<style scoped>
.chart__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: var(--space-2);
}

.chart__head .card__title {
  margin-bottom: var(--space-1);
}

.chart__count {
  font-size: 13px;
}

.chart__tools {
  margin: var(--space-2) 0;
}

.chart__canvas {
  width: 100%;
  min-width: 0;
  height: 80px;
  overflow: hidden;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0;
}
</style>
