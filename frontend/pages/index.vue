<template>
  <div>
    <section class="hero">
      <h1 class="hero__title">全球 App Store 内购价格查询</h1>
      <p class="hero__lead">比较不同地区公开的内购标价，统一折算为指定货币。标价不等于实际支付成本。</p>
    </section>

    <el-skeleton v-if="catalog.loading.value && !tried" :rows="6" animated class="card" />
    <template v-else>
      <!-- 默认插槽会替换掉 description，所以错误说明也放在插槽里 -->
      <el-alert
        v-if="catalog.storefrontsError.value"
        class="card"
        type="error"
        :closable="false"
        show-icon
        title="地区清单不可用"
      >
        <p class="page__error">{{ describeError(catalog.storefrontsError.value) }}</p>
        <el-button size="small" @click="catalog.load">重试</el-button>
      </el-alert>
      <AppSearchForm
        v-else
        :storefronts="catalog.storefronts.value"
        :currencies="catalog.currencies.value?.currencies ?? []"
        :default-currency="catalog.currencies.value?.default ?? null"
        @submitted="goToTask"
      />
      <p v-if="catalog.currenciesError.value && !catalog.storefrontsError.value" class="hint">
        目标货币清单暂时取不到，请直接填写三位货币代码（{{ describeError(catalog.currenciesError.value) }}）。
      </p>
    </template>

    <RecentTasks />
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { describeError } from '~/utils/api'

useHead({ title: '价格查询 · App Store 内购价格查询与比价' })

const catalog = useCatalog()
const tried = ref(false)

onMounted(async () => {
  await catalog.load()
  tried.value = true
})

function goToTask(taskId: string): void {
  void navigateTo(`/tasks/${taskId}`)
}
</script>

<style scoped>
.hero {
  margin-bottom: var(--space-4);
}

.hero__title {
  font-size: 24px;
  margin: 0 0 var(--space-1);
}

.hero__lead {
  color: var(--color-muted);
  margin: 0;
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
}

.page__error {
  margin: 0 0 var(--space-2);
}
</style>
