<template>
  <section class="card summary" aria-labelledby="summary-title">
    <div class="summary__head">
      <div class="summary__identity">
        <h1 id="summary-title" class="summary__name">{{ name }}</h1>
        <p class="muted summary__meta">
          App ID <span class="mono">{{ task.app_id }}</span> · 公开内购标价
        </p>
      </div>
      <div class="actions">
        <el-button :loading="refreshing" @click="emit('refresh')">刷新价格</el-button>
        <el-dropdown trigger="click" @command="exportAs">
          <el-button :loading="exporting">
            导出<el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="csv">导出 CSV</el-dropdown-item>
              <el-dropdown-item command="json">导出 JSON</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <dl class="summary__facts">
      <div>
        <dt>原始页面</dt>
        <dd>
          <a v-if="storePage" :href="storePage" target="_blank" rel="noopener noreferrer">在 App Store 查看</a>
          <span v-else>—</span>
        </dd>
      </div>
      <div>
        <dt>采集时间范围</dt>
        <dd class="number">{{ collected }}</dd>
      </div>
      <div>
        <dt>地区覆盖</dt>
        <dd>
          <span class="number">有效比价 {{ validCount }} / 请求 {{ task.total_regions }}</span>
          <a v-if="abnormalCount > 0" href="#unmatched" class="summary__abnormal" @click.prevent="emit('show-abnormal')">
            查看异常地区（{{ abnormalCount }}）
          </a>
        </dd>
      </div>
      <div>
        <dt>目标货币</dt>
        <dd>{{ targetCurrency }}</dd>
      </div>
    </dl>

    <p v-if="cacheHits > 0" class="hint">
      其中 {{ cacheHits }} 个地区的价格来自缓存，采集时间是当初抓取的时间。
    </p>
    <p v-if="abnormalCount > 0" class="hint hint--warning">
      有 {{ abnormalCount }} 个地区没有有效价格，它们不进入排名。
    </p>
    <p class="hint">标价不等于实际支付成本；金额按公开页面展示的标价折算。</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'

import type { AppView, ExportFormat, RegionView, TaskView } from '~/types/api'
import { timeRange } from '~/utils/format'

const props = defineProps<{
  task: TaskView
  app: AppView | null
  regions: RegionView[]
  /** 当前商品有有效价格的地区数。 */
  validCount: number
  /** 当前商品没有有效价格的地区数（不可用、未展示、异常等）。 */
  abnormalCount: number
  targetCurrency: string
  /** 当前商品各条目的采集时间。 */
  collectedAt: (string | null)[]
}>()

const emit = defineEmits<{
  refresh: []
  export: [format: ExportFormat]
  'show-abnormal': []
}>()

const refreshing = ref(false)
const exporting = ref(false)

const name = computed(() => props.app?.name || `App ${props.task.app_id}`)

/** 原始页面：优先用拿到了页面的地区，其次任何一个有来源链接的地区。 */
const storePage = computed(() => {
  const withPage = props.regions.find(
    (item) => item.source_url && ['SUCCESS', 'PARTIAL_PARSE', 'NO_IAP', 'NOT_LISTED'].includes(item.status)
  )
  const page = withPage ?? props.regions.find((item) => item.source_url)
  return page?.source_url ?? null
})

const collected = computed(() =>
  timeRange([...props.collectedAt, ...props.regions.map((item) => item.checked_at)])
)

const cacheHits = computed(() => props.regions.filter((item) => item.cache_hit).length)

function exportAs(format: ExportFormat): void {
  exporting.value = true
  emit('export', format)
  exporting.value = false
}

defineExpose({ exportAs })
</script>

<style scoped>
.summary__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-3);
}

.summary__identity {
  min-width: 0;
}

.summary__name {
  font-size: 22px;
  margin: 0;
  overflow-wrap: anywhere;
}

.summary__meta {
  margin: var(--space-1) 0 0;
}

.summary__facts {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2) var(--space-6);
  margin: var(--space-3) 0 0;
}

.summary__facts dt {
  color: var(--color-muted);
  font-size: 13px;
}

.summary__facts dd {
  margin: 0;
}

.summary__abnormal {
  margin-left: var(--space-2);
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: var(--space-1) 0 0;
}

.hint--warning {
  color: var(--color-warning);
}
</style>
