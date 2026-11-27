<template>
  <el-dialog
    :model-value="modelValue"
    title="手动分组"
    width="min(560px, 92vw)"
    :close-on-click-modal="false"
    class="group-dialog"
    @update:model-value="emit('update:modelValue', Boolean($event))"
    @closed="reset"
  >
    <p class="group-dialog__lead">把选中的 {{ items.length }} 个商品归到一起：</p>
    <ul class="group-dialog__items">
      <li v-for="item in items" :key="item.snapshot_id">
        {{ regionName(item.country_code) }}：{{ item.local_name }}
        <span class="muted">（{{ item.raw_price }}）</span>
      </li>
    </ul>

    <el-radio-group v-model="mode" class="group-dialog__mode" aria-label="归组方式">
      <el-radio value="new">归为新商品</el-radio>
      <el-radio value="existing" :disabled="attachable.length === 0">并入已有商品</el-radio>
    </el-radio-group>

    <div v-if="mode === 'new'" class="group-dialog__field">
      <label for="group-name">新商品名称</label>
      <el-input
        id="group-name"
        v-model="name"
        maxlength="200"
        placeholder="例如：去广告"
        aria-describedby="group-name-hint"
        @input="error = null"
      />
      <p id="group-name-hint" class="hint">这些条目会成为一个新的标准商品，各地区的价格按它来比较。</p>
    </div>
    <div v-else class="group-dialog__field">
      <!-- 用原生的 label 关联输入框：Element Plus 不会把 aria-labelledby 传给里面的输入框 -->
      <label for="group-target">目标商品</label>
      <el-select
        id="group-target"
        v-model="target"
        class="group-dialog__select"
        placeholder="选择要并入的标准商品"
        @update:model-value="error = null"
      >
        <el-option v-for="product in attachable" :key="product.id" :label="product.name" :value="product.key" />
      </el-select>
    </div>

    <p v-if="error" class="group-dialog__error" role="alert">{{ describeError(error) }}</p>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="!valid" @click="save">
        保存并重新归并
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import type {
  MappingGroup,
  MappingsRequest,
  MappingsView,
  StorefrontView,
  UnmatchedItemView,
} from '~/types/api'
import { asApiError, describeError, type ApiError } from '~/utils/api'

const props = defineProps<{
  modelValue: boolean
  /** 选中的未匹配条目。 */
  items: UnmatchedItemView[]
  /** 当前结果里的标准商品，用来选“并入哪个”。 */
  products: { id: string; key: string; name: string }[]
  /** 已有的人工分组：接口是整体替换，保存时必须带上它们。 */
  mappings: MappingGroup[]
  appId: string
  storefronts: StorefrontView[]
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  saved: [view: MappingsView]
}>()

const api = useApiClient()

const mode = ref<'new' | 'existing'>('new')
const name = ref('')
const target = ref('')
const saving = ref(false)
const error = ref<ApiError | null>(null)

/** 每个标准商品在下拉里只出现一次。 */
const attachable = computed(() => {
  const seen = new Set<string>()
  return props.products.filter((product) => {
    if (seen.has(product.key)) {
      return false
    }
    seen.add(product.key)
    return true
  })
})

const names = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))

function regionName(code: string): string {
  return `${names.value.get(code) ?? code} ${code.toUpperCase()}`
}

const valid = computed(
  () => props.items.length > 0 && (mode.value === 'new' ? name.value.trim().length > 0 : target.value !== '')
)

function reset(): void {
  mode.value = 'new'
  name.value = ''
  target.value = ''
  error.value = null
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      // 打开时选一个能用的方式：没有可并入的商品就只能新建
      mode.value = attachable.value.length === 0 ? 'new' : mode.value
    }
  }
)

async function save(): Promise<void> {
  if (!valid.value || saving.value) {
    return
  }
  const payload: MappingsRequest = {
    groups: [
      ...props.mappings.map((group) => ({
        members: group.members.map((member) => ({ region: member.region, name: member.name })),
        label: group.label,
        target: group.target,
      })),
      {
        members: props.items.map((item) => ({ region: item.country_code, name: item.local_name })),
        ...(mode.value === 'new' ? { label: name.value.trim() } : { target: target.value }),
      },
    ],
  }
  saving.value = true
  error.value = null
  try {
    const view = await api.put<MappingsView>(`/apps/${props.appId}/mappings`, payload)
    emit('update:modelValue', false)
    emit('saved', view)
  } catch (caught) {
    // 被拒绝（例如同一条目属于两个分组）：对话框不关，说出原因，选中的条目不变
    error.value = asApiError(caught)
  } finally {
    saving.value = false
  }
}

defineExpose({ save, valid, mode, name, target })
</script>

<style scoped>
.group-dialog__lead {
  margin: 0 0 var(--space-2);
}

.group-dialog__items {
  margin: 0 0 var(--space-3);
  padding-left: var(--space-4);
  max-height: 160px;
  overflow-y: auto;
}

.group-dialog__mode {
  margin-bottom: var(--space-3);
}

.group-dialog__field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  margin-top: var(--space-2);
}

.group-dialog__select {
  width: 100%;
}

.group-dialog__error {
  color: var(--color-danger);
  margin: var(--space-2) 0 0;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0;
}
</style>
