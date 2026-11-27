<template>
  <div class="selector">
    <el-select
      :model-value="modelValue"
      class="selector__control"
      multiple
      filterable
      collapse-tags
      collapse-tags-tooltip
      :max-collapse-tags="8"
      placeholder="搜索中文名、英文名或地区代码"
      aria-label="选择地区"
      :filter-method="filter"
      :disabled="disabled"
      @update:model-value="emit('update:modelValue', $event as string[])"
    >
      <el-option-group v-for="group in groups" :key="group.label" :label="group.label">
        <el-option
          v-for="item in group.items"
          :key="item.country_code"
          :value="item.country_code"
          :label="`${item.name_zh} ${item.country_code.toUpperCase()}`"
        >
          <span>{{ item.name_zh }}</span>
          <span class="selector__meta">{{ item.name_en }} · {{ item.country_code.toUpperCase() }}</span>
        </el-option>
      </el-option-group>
      <template #empty>
        <p class="selector__empty">没有匹配的地区</p>
      </template>
    </el-select>
    <div class="selector__toolbar">
      <el-button size="small" :disabled="disabled" @click="emit('update:modelValue', [...enabledCodes])">
        全选
      </el-button>
      <el-button size="small" :disabled="disabled" @click="emit('update:modelValue', [])">清空</el-button>
      <span class="selector__count" aria-live="polite">已选 {{ modelValue.length }} 个地区</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

import type { StorefrontView } from '~/types/api'
import { storefrontGroup } from '~/utils/labels'

const props = withDefaults(
  defineProps<{
    /** 全部已配置的地区（含未启用的，这里只用启用的）。 */
    storefronts: StorefrontView[]
    modelValue: string[]
    disabled?: boolean
  }>(),
  { disabled: false }
)

const emit = defineEmits<{ 'update:modelValue': [value: string[]] }>()

const keyword = ref('')

const enabled = computed(() => props.storefronts.filter((item) => item.enabled))
const enabledCodes = computed(() => enabled.value.map((item) => item.country_code))

/** 按中文名、英文名或代码搜索，大小写不敏感。 */
function matches(item: StorefrontView, word: string): boolean {
  const needle = word.trim().toLowerCase()
  return (
    needle === '' ||
    item.name_zh.includes(needle) ||
    item.name_en.toLowerCase().includes(needle) ||
    item.country_code.includes(needle)
  )
}

const filter = (query: string): void => {
  keyword.value = query
}

const groups = computed(() => {
  const byGroup = new Map<string, StorefrontView[]>()
  for (const item of enabled.value.filter((entry) => matches(entry, keyword.value))) {
    const label = storefrontGroup(item.group)
    const bucket = byGroup.get(label)
    if (bucket) {
      bucket.push(item)
    } else {
      byGroup.set(label, [item])
    }
  }
  return [...byGroup].map(([label, items]) => ({ label, items }))
})

defineExpose({ filter, groups })
</script>

<style scoped>
.selector {
  width: 100%;
  min-width: 0;
}

.selector__control {
  width: 100%;
}

.selector__meta {
  float: right;
  color: var(--color-muted);
  font-size: 12px;
}

.selector__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-2);
}

.selector__toolbar .el-button + .el-button {
  margin-left: 0;
}

.selector__count {
  color: var(--color-muted);
  font-size: 13px;
}

.selector__empty {
  padding: var(--space-3);
  text-align: center;
  color: var(--color-muted);
}
</style>
