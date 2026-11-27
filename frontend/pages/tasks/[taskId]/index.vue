<template>
  <div>
    <section v-if="notFound" class="card" role="alert">
      <h1 class="card__title">任务不存在</h1>
      <p>{{ describeError(notFound) }}</p>
      <NuxtLink to="/">返回查询页</NuxtLink>
    </section>

    <el-skeleton v-else-if="task === null" :rows="6" animated class="card" />

    <template v-else>
      <TaskProgress :task="task" :app-name="appName" :poll-error="polling.error.value">
        <template #actions>
          <div class="actions">
            <el-button v-if="unfinished" type="danger" plain :loading="busy === 'cancel'" @click="cancel">
              取消剩余任务
            </el-button>
            <el-button v-if="finished && canRetry" :loading="busy === 'retry'" @click="retry">
              重试失败地区
            </el-button>
            <el-button v-if="finished && canRecheck" :loading="busy === 'recheck'" @click="recheck">
              重新检查不可用地区
            </el-button>
            <NuxtLink v-if="task.result_available || finished" class="el-button el-button--primary" :to="resultsPath">
              {{ resultLinkText }}
            </NuxtLink>
          </div>
          <p v-if="actionError" class="page-task__error" role="alert">{{ describeError(actionError) }}</p>
        </template>
      </TaskProgress>

      <RegionStatusTable :regions="regions" :storefronts="catalog.storefronts.value" />
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessageBox } from 'element-plus'

import type { AppView, RegionList, RegionView, TaskView } from '~/types/api'
import { asApiError, describeError, type ApiError } from '~/utils/api'
import { UNFINISHED_TASK_STATUSES } from '~/utils/labels'
import { useTasksStore } from '~/stores/tasks'

// 换一个任务就是换一个页面，不沿用上一个任务的轮询与状态
definePageMeta({ key: (route) => route.fullPath })

const route = useRoute()
const api = useApiClient()
const tasks = useTasksStore()
const catalog = useCatalog()

const taskId = computed(() => String(route.params.taskId ?? ''))
const task = ref<TaskView | null>(null)
const regions = ref<RegionView[]>([])
const appName = ref<string | null>(null)
const notFound = ref<ApiError | null>(null)
const actionError = ref<ApiError | null>(null)
const busy = ref<'cancel' | 'retry' | 'recheck' | null>(null)

const unfinished = computed(() => task.value !== null && UNFINISHED_TASK_STATUSES.includes(task.value.status))
const finished = computed(() => task.value !== null && !unfinished.value)
const canRetry = computed(() => regions.value.some((item) => item.retryable))
const canRecheck = computed(() => regions.value.some((item) => item.status === 'UNAVAILABLE'))
const resultsPath = computed(() => `/tasks/${taskId.value}/results`)
/** 任务结束后总能进入结果页：没有可比的价格时，那里保留着地区清单与原因（AC-32）。 */
const resultLinkText = computed(() => {
  if (task.value !== null && !task.value.result_available) {
    return '查看地区结果'
  }
  return unfinished.value ? '查看已有结果（临时视图）' : '查看已有结果'
})
useHead({ title: () => `任务 ${taskId.value} · App Store 内购价格查询与比价` })

async function refresh(): Promise<void> {
  const [detail, list] = await Promise.all([
    api.get<TaskView>(`/tasks/${taskId.value}`),
    api.get<RegionList>(`/tasks/${taskId.value}/regions`),
  ])
  task.value = detail
  regions.value = list.items
  if (appName.value === null) {
    void api
      .get<AppView>(`/apps/${detail.app_id}`)
      .then((app) => {
        appName.value = app.name
      })
      .catch(() => {
        appName.value = ''
      })
  }
}

const polling = useTaskPolling(
  async () => {
    try {
      await refresh()
    } catch (caught) {
      const error = asApiError(caught)
      if (error.status === 404) {
        notFound.value = error // 任务在服务端已经不存在：停下来，给出提示
      } else {
        throw caught
      }
    }
  },
  // 任务还没取到时继续查；取到后看它是否已经结束
  () =>
    notFound.value !== null ||
    (task.value !== null && !UNFINISHED_TASK_STATUSES.includes(task.value.status))
)

async function confirm(text: string, title: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(text, title, {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
    return true
  } catch {
    return false
  }
}

/** 取消、重试与重新检查：服务端拒绝时把原因留在页面上（需求文档 §6.4）。 */
async function run(
  name: 'cancel' | 'retry' | 'recheck',
  path: string,
  question: string,
  title: string,
  onCreated: (view: TaskView) => Promise<void> | void
): Promise<void> {
  if (busy.value !== null) {
    return
  }
  actionError.value = null
  if (!(await confirm(question, title))) {
    return
  }
  busy.value = name
  try {
    const result = await api.post<TaskView>(`/tasks/${taskId.value}/${path}`)
    await onCreated(result)
  } catch (caught) {
    actionError.value = asApiError(caught)
  } finally {
    busy.value = null
  }
}

async function cancel(): Promise<void> {
  await run('cancel', 'cancel', '取消后不再抓取剩余地区，已完成的地区结果保留。', '取消剩余任务', async (view) => {
    task.value = view
    await refresh()
  })
}

async function retry(): Promise<void> {
  await run('retry', 'retry', '只为失败的地区新建一个任务，原任务保留。', '重试失败地区', async (view) => {
    tasks.remember(view.task_id)
    await navigateTo(`/tasks/${view.task_id}`)
  })
}

async function recheck(): Promise<void> {
  await run(
    'recheck',
    'recheck',
    '跳过缓存，重新确认不可用的地区；原任务保留。',
    '重新检查不可用地区',
    async (view) => {
      tasks.remember(view.task_id)
      await navigateTo(`/tasks/${view.task_id}`)
    }
  )
}

onMounted(async () => {
  tasks.remember(taskId.value)
  void catalog.load()
  polling.start() // 第一次查询就是加载；任务已经结束的话查完即停
})

defineExpose({ cancel, retry, recheck, refresh })
</script>

<style scoped>
.page-task__error {
  color: var(--color-danger);
  margin: var(--space-2) 0 0;
}
</style>
