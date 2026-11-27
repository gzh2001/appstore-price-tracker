<template>
  <section class="card regions" aria-labelledby="regions-title">
    <div class="regions__head">
      <h2 id="regions-title" class="card__title">地区执行记录</h2>
      <el-checkbox v-model="onlyFailed" aria-label="仅看失败">仅看失败</el-checkbox>
    </div>
    <p v-if="shown.length === 0" class="muted">{{ regions.length === 0 ? '还没有地区记录。' : '没有失败的地区。' }}</p>
    <div v-else class="scroll-x">
      <el-table :data="shown" size="small" row-key="country_code">
        <el-table-column type="expand">
          <template #default="{ row }">
            <dl class="regions__detail">
              <template v-for="item in detail(row as RegionView)" :key="item.label">
                <dt>{{ item.label }}</dt>
                <dd>{{ item.value }}</dd>
              </template>
            </dl>
          </template>
        </el-table-column>
        <el-table-column label="地区" min-width="170" fixed>
          <template #default="{ row }">
            <span>{{ nameOf(row as RegionView) }}</span>
            <span class="muted regions__code">{{ (row as RegionView).country_code.toUpperCase() }}</span>
            <el-tag v-if="(row as RegionView).cache_hit" size="small" type="info" effect="plain" disable-transitions>
              缓存命中
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" min-width="170">
          <template #default="{ row }">
            <StatusTag kind="region" :status="(row as RegionView).status" />
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="220" v-if="!narrow">
          <template #default="{ row }">
            <span>{{ explain(row as RegionView) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="采集时间" min-width="150" v-if="!narrow">
          <template #default="{ row }">
            <span class="number">{{ formatTime((row as RegionView).checked_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源" min-width="90">
          <template #default="{ row }">
            <a
              v-if="sourceOf(row as RegionView)"
              :href="sourceOf(row as RegionView)"
              target="_blank"
              rel="noopener noreferrer"
            >
              Apple 页面
            </a>
            <span v-else>—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

import type { RegionView, StorefrontView } from '~/types/api'
import { formatTime } from '~/utils/format'

/** 进度里算作“失败”的地区状态。 */
const FAILED: readonly string[] = ['NETWORK_ERROR', 'REGION_MISMATCH', 'RATE_LIMITED', 'ACCESS_DENIED', 'PARSE_ERROR']

const props = defineProps<{
  regions: RegionView[]
  storefronts: StorefrontView[]
}>()

const onlyFailed = ref(false)

/** 手机上不渲染“说明”和“采集时间”列，展开一行能看到同样的内容。 */
const narrow = useNarrowScreen()

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

const shown = computed(() =>
  onlyFailed.value ? props.regions.filter((item) => FAILED.includes(item.status)) : props.regions
)

function nameOf(row: RegionView): string {
  return names.value.get(row.country_code) ?? row.country_code.toUpperCase()
}

function sourceOf(row: RegionView): string | undefined {
  return row.source_url ?? undefined
}

/** 一句话说明这个地区的结果：有判定原因用判定原因，否则用错误码。 */
function explain(row: RegionView): string {
  if (row.status === 'UNAVAILABLE') {
    return row.availability_reason ?? '应用未上架/不可用'
  }
  if (row.status === 'RETRY_WAIT' && row.next_retry_at) {
    return `${formatTime(row.next_retry_at)} 重试（第 ${row.attempts + 1} 次）`
  }
  if (row.availability_reason) {
    return row.availability_reason
  }
  if (row.error_code) {
    return row.error_code.replaceAll('_', ' ')
  }
  if (FAILED.includes(row.status) || row.status === 'AVAILABILITY_UNKNOWN') {
    return '没有拿到页面，可重试'
  }
  return row.status === 'SUCCESS' || row.status === 'PENDING' || row.status === 'FETCHING' ? '—' : '展开查看详情'
}

const EVIDENCE: Record<string, string> = {
  OTHER_REGION_OK: '同一任务里别的地区拿到了页面',
  ITUNES_LOOKUP: 'iTunes Lookup 显示应用在参照地区存在',
}

/** 展开后的详情：判定原因、证据、检查时间与原始链接（需求文档 §6.5）。 */
function detail(row: RegionView): { label: string; value: string }[] {
  const items = [
    { label: '判定原因', value: row.availability_reason ?? '—' },
    { label: '证据', value: row.evidence_type ? (EVIDENCE[row.evidence_type] ?? row.evidence_type) : '—' },
    { label: 'HTTP 状态', value: row.http_status === null ? '—' : String(row.http_status) },
    { label: '检查时间', value: formatTime(row.checked_at) },
    { label: '尝试次数', value: String(row.attempts) },
    { label: '下次重试', value: formatTime(row.next_retry_at) },
    { label: '缓存到期', value: formatTime(row.cache_expires_at) },
    { label: '错误码', value: row.error_code ?? '—' },
    { label: '来源', value: row.source_url ?? '—' },
    { label: '最终地址', value: row.final_url ?? '—' },
  ]
  return items
}

defineExpose({ shown, explain, detail })
</script>

<style scoped>
.regions__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-2);
}

.regions__code {
  margin-left: var(--space-2);
  font-size: 12px;
}

.regions__detail {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--space-1) var(--space-4);
  margin: 0;
  padding: var(--space-2) var(--space-4);
  font-size: 13px;
}

.regions__detail dt {
  color: var(--color-muted);
}

.regions__detail dd {
  margin: 0;
  word-break: break-all;
}
</style>
