<template>
  <form class="search card" novalidate aria-label="查询表单" @submit.prevent="submit">
    <div class="field">
      <label for="app-input" class="field__label">App Store 链接或 App ID</label>
      <el-input
        id="app-input"
        v-model="app"
        class="field__control"
        clearable
        placeholder="https://apps.apple.com/us/app/id6475594930 或 6475594930"
        :disabled="submitting"
        @input="appError = null"
      />
      <p v-if="appError" class="field__error" role="alert">{{ appError }}</p>
    </div>

    <fieldset class="field field--flat">
      <legend class="field__label">地区范围</legend>
      <el-radio-group v-model="scope" class="scope" :disabled="submitting">
        <el-radio v-for="option in scopeOptions" :key="option.value" :value="option.value" :disabled="option.disabled">
          {{ option.label }}
        </el-radio>
      </el-radio-group>
      <p v-if="scope === 'all'" class="hint">地区较多，查询可能耗时较长，完成时间取决于上游的限速。</p>
      <p v-else-if="regions.length" class="hint">已选 {{ regions.length }} 个地区：{{ regionNames }}</p>
    </fieldset>

    <div v-if="scope === 'custom'" class="field">
      <span class="field__label" id="storefront-label">选择地区</span>
      <StorefrontSelector
        v-model="custom"
        :storefronts="storefronts"
        :disabled="submitting"
        aria-labelledby="storefront-label"
      />
    </div>

    <div class="row">
      <div class="field field--currency">
        <span class="field__label" id="currency-label">目标货币</span>
        <CurrencySelector v-if="currencies.length" v-model="currency" :currencies="currencies" :disabled="submitting" />
        <el-input
          v-else
          v-model="currency"
          class="field__control"
          placeholder="三位货币代码，例如 CNY"
          maxlength="3"
          aria-labelledby="currency-label"
          :disabled="submitting"
          @input="currency = currency.toUpperCase()"
        />
      </div>
      <div class="field field--refresh">
        <el-checkbox v-model="forceRefresh" :disabled="submitting">强制刷新</el-checkbox>
        <p class="hint">跳过价格缓存，查询会变慢；仍受全局限速约束。</p>
      </div>
    </div>

    <div class="actions">
      <el-button type="primary" native-type="submit" :loading="submitting" :disabled="cooldown > 0">
        {{ cooldown > 0 ? `${cooldown} 秒后可重试` : '开始查询' }}
      </el-button>
    </div>
    <p v-if="notice" class="notice" role="alert">{{ notice }}</p>
    <p v-if="formError" class="field__error" role="alert">{{ formError }}</p>
  </form>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'

import { usePreferencesStore } from '~/stores/preferences'
import { useTasksStore } from '~/stores/tasks'
import type { CreateTaskRequest, StorefrontView, TaskCreated } from '~/types/api'
import { asApiError, describeError, isCapacity } from '~/utils/api'
import { COMMON_REGIONS, looksLikeApp, regionOfLink } from '~/utils/labels'

type Scope = 'link' | 'preset' | 'custom' | 'all'

const props = defineProps<{
  storefronts: StorefrontView[]
  /** 服务端支持的目标货币；取不到时是空数组，改由用户直接填代码。 */
  currencies: string[]
  defaultCurrency: string | null
}>()

const emit = defineEmits<{ submitted: [taskId: string] }>()

const api = useApiClient()
const preferences = usePreferencesStore()
const tasks = useTasksStore()

const app = ref('')
const scope = ref<Scope>('preset')
const custom = ref<string[]>([...preferences.defaultRegions])
const chosenCurrency = ref(preferences.targetCurrency ?? '')
const forceRefresh = ref(false)
const submitting = ref(false)
const cooldown = ref(0)
const appError = ref<string | null>(null)
const formError = ref<string | null>(null)
const notice = ref<string | null>(null)

const enabled = computed(() => props.storefronts.filter((item) => item.enabled))
const enabledCodes = computed(() => new Set(enabled.value.map((item) => item.country_code)))
const nameOf = computed(() => new Map(props.storefronts.map((item) => [item.country_code, item.name_zh])))
const linkRegion = computed(() => regionOfLink(app.value))
const linkRegionEnabled = computed(
  () => linkRegion.value !== null && enabledCodes.value.has(linkRegion.value)
)
const preset = computed(() => COMMON_REGIONS.filter((code) => enabledCodes.value.has(code)))
const customValid = computed(() => custom.value.filter((code) => enabledCodes.value.has(code)))

const scopeOptions = computed(() => [
  {
    value: 'link' as Scope,
    label: `原链接地区${linkRegion.value ? `（${nameOf.value.get(linkRegion.value) ?? linkRegion.value}）` : ''}`,
    disabled: !linkRegionEnabled.value,
  },
  { value: 'preset' as Scope, label: `常用地区（${preset.value.length}）` },
  { value: 'custom' as Scope, label: `自定义地区（${customValid.value.length}）` },
  { value: 'all' as Scope, label: `全部已启用地区（${enabledCodes.value.size}）` },
])

const regions = computed(() => {
  if (scope.value === 'link') {
    return linkRegion.value ? [linkRegion.value] : []
  }
  if (scope.value === 'preset') {
    return preset.value
  }
  if (scope.value === 'custom') {
    return customValid.value
  }
  return [...enabledCodes.value]
})

const regionNames = computed(() => {
  const names = regions.value.slice(0, 8).map((code) => nameOf.value.get(code) ?? code.toUpperCase())
  return regions.value.length > 8 ? `${names.join('、')} 等` : names.join('、')
})

const currency = computed({
  get: () => chosenCurrency.value || props.defaultCurrency || '',
  set: (value: string) => {
    chosenCurrency.value = value
  },
})

// 链接里没有可用地区时，不能停在“原链接地区”上
watch(linkRegionEnabled, (usable) => {
  if (!usable && scope.value === 'link') {
    scope.value = 'preset'
  }
})

// 队列已满：按 Retry-After 让提交按钮倒计时
let timer: ReturnType<typeof setInterval> | null = null
function startCountdown(seconds: number): void {
  cooldown.value = Math.max(seconds, 1)
  if (timer === null) {
    timer = setInterval(() => {
      cooldown.value -= 1
      if (cooldown.value <= 0 && timer !== null) {
        clearInterval(timer)
        timer = null
      }
    }, 1000)
  }
}
onUnmounted(() => {
  if (timer !== null) {
    clearInterval(timer)
  }
})

async function submit(): Promise<void> {
  if (submitting.value || cooldown.value > 0) {
    return
  }
  appError.value = null
  formError.value = null
  notice.value = null
  if (!looksLikeApp(app.value)) {
    appError.value = '请输入合法的 App Store URL 或数字 App ID'
    return
  }
  if (scope.value !== 'all' && regions.value.length === 0) {
    formError.value = '请至少选择一个地区'
    return
  }
  if (!currency.value) {
    formError.value = '请选择目标货币'
    return
  }

  const payload: CreateTaskRequest = {
    app: app.value.trim(),
    region_mode: scope.value === 'all' ? 'all' : 'selected',
    regions: regions.value,
    target_currency: currency.value.toUpperCase(),
    force_refresh: forceRefresh.value,
  }
  submitting.value = true
  try {
    const created = await api.post<TaskCreated>('/tasks', payload)
    if (scope.value === 'preset' || scope.value === 'custom') {
      preferences.defaultRegions = regions.value
    }
    preferences.targetCurrency = payload.target_currency
    tasks.remember(created.task_id)
    emit('submitted', created.task_id)
  } catch (caught) {
    const error = asApiError(caught)
    if (isCapacity(error)) {
      notice.value = '当前查询任务较多，请稍后重试'
      startCountdown(error.retryAfter ?? 5)
    } else if (error.code === 'INVALID_APP') {
      appError.value = error.message
    } else {
      formError.value = describeError(error)
    }
  } finally {
    submitting.value = false
  }
}

defineExpose({ submit })
</script>

<style scoped>
.search {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  min-width: 0;
  border: 0;
  margin: 0;
  padding: 0;
}

.field--flat {
  padding: 0;
}

.field__label {
  font-weight: 600;
  margin-bottom: var(--space-1);
}

.field__control {
  width: 100%;
}

.field__error {
  color: var(--color-danger);
  margin: 0;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: 0;
}

.scope {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-1) var(--space-4);
}

.row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
}

.field--currency {
  flex: 1 1 220px;
}

.field--refresh {
  flex: 1 1 260px;
}

.notice {
  color: var(--color-warning);
  margin: 0;
}
</style>
