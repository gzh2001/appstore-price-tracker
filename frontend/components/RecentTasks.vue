<template>
  <section class="card recent" aria-labelledby="recent-title">
    <h2 id="recent-title" class="card__title">最近查询</h2>
    <p v-if="tasks.recentIds.length === 0" class="muted">还没有查询记录。</p>
    <template v-else>
      <el-skeleton v-if="loading" :rows="2" animated />
      <div v-else class="scroll-x">
        <el-table :data="rows" size="small" row-key="task_id">
          <el-table-column label="应用" min-width="180">
            <template #default="{ row }">
              <span>{{ row.name ?? row.app_id }}</span>
              <span class="muted recent__app-id">{{ row.app_id }}</span>
            </template>
          </el-table-column>
          <el-table-column label="地区数" width="90" align="right">
            <template #default="{ row }">
              <span class="number">{{ row.total_regions }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="150">
            <template #default="{ row }">
              <StatusTag kind="task" :status="row.status" />
            </template>
          </el-table-column>
          <el-table-column label="时间" width="170">
            <template #default="{ row }">
              <span class="number">{{ formatTime(row.created_at) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }">
              <NuxtLink :to="taskPath(row as Row)">查看</NuxtLink>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import { useTasksStore } from '~/stores/tasks'
import type { AppView, TaskView } from '~/types/api'
import { formatTime } from '~/utils/format'
import { UNFINISHED_TASK_STATUSES } from '~/utils/labels'

interface Row extends TaskView {
  name: string | null
}

const api = useApiClient()
const tasks = useTasksStore()
const rows = ref<Row[]>([])
const loading = ref(false)

function taskPath(task: TaskView): string {
  const finished = !UNFINISHED_TASK_STATUSES.includes(task.status)
  return finished && task.result_available ? `/tasks/${task.task_id}/results` : `/tasks/${task.task_id}`
}

/** 详情每次从接口取；服务端说任务不存在了，就从记录里去掉。 */
async function refresh(): Promise<void> {
  if (tasks.recentIds.length === 0) {
    rows.value = []
    return
  }
  loading.value = true
  const details = await Promise.allSettled(
    tasks.recentIds.map((id) => api.get<TaskView>(`/tasks/${id}`))
  )
  const kept: TaskView[] = []
  details.forEach((detail, index) => {
    if (detail.status === 'fulfilled') {
      kept.push(detail.value)
    } else if (asNotFound(detail.reason)) {
      tasks.forget(tasks.recentIds[index])
    }
  })
  const apps = new Map<string, string | null>()
  const appIds = [...new Set(kept.map((task) => task.app_id))]
  const infos = await Promise.allSettled(appIds.map((id) => api.get<AppView>(`/apps/${id}`)))
  infos.forEach((info, index) => {
    apps.set(appIds[index], info.status === 'fulfilled' ? info.value.name : null)
  })
  rows.value = kept.map((task) => ({ ...task, name: apps.get(task.app_id) ?? null }))
  loading.value = false
}

function asNotFound(error: unknown): boolean {
  return Boolean(error) && (error as { status?: number }).status === 404
}

onMounted(refresh)
watch(
  () => tasks.recentIds.slice(),
  () => {
    void refresh()
  }
)
</script>

<style scoped>
.recent__app-id {
  margin-left: var(--space-2);
  font-size: 12px;
}
</style>
