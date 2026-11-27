<template>
  <section id="unmatched" class="card unmatched" aria-labelledby="unmatched-title">
    <h2 id="unmatched-title" class="card__title">
      未匹配商品<span v-if="items.length" class="unmatched__count">{{ items.length }} 项</span>
    </h2>
    <p class="hint">
      这些商品无法可靠地归到任何标准商品，不进入比价。可以手动把它们归为一个新商品，或并入已有商品。
    </p>
    <p v-if="items.length === 0" class="muted">没有未匹配的商品。</p>
    <template v-else>
      <div class="actions unmatched__toolbar">
        <el-button type="primary" :disabled="selected.length === 0" @click="dialogOpen = true">
          {{ selected.length ? `把选中的 ${selected.length} 项归组` : '归组' }}
        </el-button>
      </div>
      <div class="scroll-x">
        <el-table
          :data="items"
          size="small"
          row-key="snapshot_id"
          @selection-change="onSelection"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column label="地区" min-width="150">
            <template #default="{ row }">
              <span>{{ regionName((row as UnmatchedItemView).country_code) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="原始商品名" min-width="180">
            <template #default="{ row }">
              <span>{{ (row as UnmatchedItemView).local_name }}</span>
            </template>
          </el-table-column>
          <el-table-column label="价格" min-width="110" align="right">
            <template #default="{ row }">
              <span class="number">{{ (row as UnmatchedItemView).raw_price }}</span>
            </template>
          </el-table-column>
          <el-table-column label="货币" width="84">
            <template #default="{ row }">
              <span>{{ (row as UnmatchedItemView).currency ?? '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="无法匹配的原因" min-width="220">
            <template #default="{ row }">
              <span>{{ (row as UnmatchedItemView).reason }}</span>
            </template>
          </el-table-column>
          <el-table-column label="候选标准商品" min-width="160">
            <template #default="{ row }">
              <template v-if="(row as UnmatchedItemView).candidates.length">
                <el-tag
                  v-for="candidate in (row as UnmatchedItemView).candidates"
                  :key="candidate.id"
                  size="small"
                  type="info"
                  effect="plain"
                  disable-transitions
                >
                  {{ candidate.name }}
                </el-tag>
              </template>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="采集时间" min-width="150">
            <template #default="{ row }">
              <span class="number">{{ formatTime((row as UnmatchedItemView).collected_at) }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </template>

    <template v-if="mappings.length">
      <h3 class="unmatched__subtitle">已有的人工分组</h3>
      <ul class="unmatched__groups">
        <li v-for="group in mappings" :key="group.group_id">
          <strong>{{ group.label || productName(group.product_key) || '未命名分组' }}</strong>
          <span class="muted">
            {{ group.members.map((member) => `${regionName(member.region)}「${member.name}」`).join('、') }}
          </span>
        </li>
      </ul>
    </template>

    <h3 class="unmatched__subtitle">异常地区</h3>
    <p v-if="abnormal.length === 0" class="muted">每个地区都拿到了页面。</p>
    <div v-else class="scroll-x">
      <el-table :data="abnormal" size="small" row-key="country_code">
        <el-table-column label="地区" min-width="150">
          <template #default="{ row }">
            <span>{{ regionName((row as RegionView).country_code) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" min-width="160">
          <template #default="{ row }">
            <StatusTag kind="region" :status="(row as RegionView).status" />
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="260">
          <template #default="{ row }">
            <span>{{ (row as RegionView).availability_reason || (row as RegionView).error_code || '—' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div class="actions unmatched__toolbar">
      <el-button v-if="retryable" :loading="busy === 'retry'" @click="emit('retry')">重试失败地区</el-button>
      <el-button v-if="recheckable" :loading="busy === 'recheck'" @click="emit('recheck')">
        重新检查不可用地区
      </el-button>
    </div>

    <ManualGroupDialog
      v-model="dialogOpen"
      :items="selected"
      :products="products"
      :mappings="mappings"
      :app-id="appId"
      :storefronts="storefronts"
      @saved="onSaved"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

import type {
  MappingGroup,
  MappingsView,
  ProductView,
  RegionView,
  StorefrontView,
  UnmatchedItemView,
} from '~/types/api'
import { formatTime } from '~/utils/format'

/** 进度里算作失败的地区状态，加上可用性未知。 */
const ABNORMAL: readonly string[] = [
  'NETWORK_ERROR',
  'REGION_MISMATCH',
  'RATE_LIMITED',
  'ACCESS_DENIED',
  'PARSE_ERROR',
  'AVAILABILITY_UNKNOWN',
]

const props = defineProps<{
  items: UnmatchedItemView[]
  products: ProductView[]
  regions: RegionView[]
  mappings: MappingGroup[]
  appId: string
  storefronts: StorefrontView[]
  busy: 'retry' | 'recheck' | null
}>()

const emit = defineEmits<{
  retry: []
  recheck: []
  /** 人工分组已保存；页面据此重新归并。 */
  grouped: [view: MappingsView]
}>()

const selected = ref<UnmatchedItemView[]>([])
const dialogOpen = ref(false)

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

function regionName(code: string): string {
  return `${names.value.get(code) ?? code} ${code.toUpperCase()}`
}

function productName(key: string): string | null {
  return props.products.find((product) => product.key === key)?.name ?? null
}

function onSelection(rows: UnmatchedItemView[]): void {
  selected.value = rows
}

const abnormal = computed(() => props.regions.filter((item) => ABNORMAL.includes(item.status)))
const retryable = computed(() => props.regions.some((item) => item.retryable))
const recheckable = computed(() => props.regions.some((item) => item.status === 'UNAVAILABLE'))

function onSaved(view: MappingsView): void {
  selected.value = []
  emit('grouped', view)
}

defineExpose({ selected, abnormal, onSelection, onSaved, dialogOpen })
</script>

<style scoped>
.unmatched__count {
  color: var(--color-muted);
  font-size: 13px;
  font-weight: 400;
  margin-left: var(--space-2);
}

.unmatched__toolbar {
  margin: var(--space-2) 0;
}

.unmatched__toolbar .el-button + .el-button {
  margin-left: 0;
}

.unmatched__subtitle {
  font-size: 15px;
  margin: var(--space-4) 0 var(--space-2);
}

.unmatched__groups {
  margin: 0;
  padding-left: var(--space-4);
}

.unmatched__groups li {
  margin-bottom: var(--space-1);
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0 0 var(--space-2);
}
</style>
