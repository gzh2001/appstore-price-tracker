<template>
  <section class="card" aria-labelledby="tasks-title">
    <h2 id="tasks-title" class="card__title">查询任务</h2>

    <!-- 默认插槽会替换掉 description，所以错误说明也放在插槽里 -->
    <el-alert v-if="error" type="error" :closable="false" show-icon title="任务列表取不到">
      <p class="tasks__error">{{ describeError(error) }}</p>
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>
    <el-skeleton v-else-if="loading && page.items.length === 0" :rows="6" animated />
    <template v-else>
      <p v-if="page.items.length === 0" class="muted">还没有查询任务。</p>
      <div v-else class="scroll-x">
        <el-table :data="page.items" size="small" row-key="task_id">
          <el-table-column label="应用" min-width="180">
            <template #default="{ row }">
              <span class="mono">{{ (row as TaskView).app_id }}</span>
            </template>
          </el-table-column>
          <el-table-column label="地区数" width="90" align="right">
            <template #default="{ row }">
              <span class="number">{{ (row as TaskView).total_regions }}</span>
            </template>
          </el-table-column>
          <el-table-column label="目标货币" width="100">
            <template #default="{ row }">
              <span>{{ (row as TaskView).target_currency }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="130">
            <template #default="{ row }">
              <StatusTag kind="task" :status="(row as TaskView).status" />
            </template>
          </el-table-column>
          <el-table-column v-if="!narrow" label="创建时间" width="160">
            <template #default="{ row }">
              <span class="number">{{ formatTime((row as TaskView).created_at) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }">
              <NuxtLink :to="taskPath(row as TaskView)">查看</NuxtLink>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <el-pagination
        v-if="page.total > PAGE_SIZE"
        class="tasks__pager"
        layout="prev, pager, next, total"
        :total="page.total"
        :page-size="PAGE_SIZE"
        :current-page="currentPage"
        background
        @update:current-page="goTo"
      />
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import type { TaskPage, TaskView } from '~/types/api'
import { asApiError, describeError } from '~/utils/api'
import { formatTime } from '~/utils/format'
import { UNFINISHED_TASK_STATUSES } from '~/utils/labels'

const PAGE_SIZE = 20

/** 手机上不渲染“创建时间”列，少滚一段。 */
const narrow = useNarrowScreen()

const route = useRoute()
const router = useRouter()
const api = useApiClient()

const page = ref<TaskPage>({ items: [], total: 0, page: 1, page_size: PAGE_SIZE })
const loading = ref(false)
const error = ref<Parameters<typeof describeError>[0] | null>(null)
const currentPage = ref(1)

function taskPath(task: TaskView): string {
  const finished = !UNFINISHED_TASK_STATUSES.includes(task.status)
  return finished && task.result_available ? `/tasks/${task.task_id}/results` : `/tasks/${task.task_id}`
}

async function load(): Promise<void> {
  loading.value = true
  try {
    page.value = await api.get<TaskPage>('/tasks', { page: currentPage.value, page_size: PAGE_SIZE })
    error.value = null
  } catch (caught) {
    error.value = asApiError(caught)
  } finally {
    loading.value = false
  }
}

function goTo(target: number): void {
  void router.push({ query: { ...route.query, page: target > 1 ? String(target) : undefined } })
}

onMounted(async () => {
  const wanted = Number(route.query.page)
  currentPage.value = Number.isInteger(wanted) && wanted > 0 ? wanted : 1
  await load()
})

watch(
  () => route.query.page,
  async (value) => {
    const wanted = Number(value)
    const next = Number.isInteger(wanted) && wanted > 0 ? wanted : 1
    if (next !== currentPage.value) {
      currentPage.value = next
      await load()
    }
  }
)

useHead({ title: '查询任务 · App Store 内购价格查询与比价' })
</script>

<style scoped>
.tasks__error {
  margin: 0 0 var(--space-2);
}

.tasks__pager {
  margin-top: var(--space-3);
  overflow-x: auto;
}
</style>
