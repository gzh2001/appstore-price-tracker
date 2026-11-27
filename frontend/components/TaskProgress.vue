<template>
  <section class="card progress" aria-labelledby="progress-title">
    <div class="progress__head">
      <div class="progress__heading">
        <h2 id="progress-title" class="card__title">{{ heading }}</h2>
        <p class="muted progress__meta">
          App ID <span class="mono">{{ task.app_id }}</span> · 目标货币 {{ task.target_currency }} ·
          {{ task.total_regions }} 个地区
        </p>
      </div>
      <StatusTag kind="task" :status="task.status" />
    </div>

    <p class="progress__stage" aria-live="polite">{{ stageText }}</p>
    <el-progress
      :percentage="task.progress.percent"
      :status="progressStatus"
      :stroke-width="14"
      aria-label="任务进度"
    />
    <p class="progress__count" aria-live="polite">
      <strong class="number">{{ task.progress.completed }}</strong> /
      {{ task.progress.total }} 个地区已完成
    </p>

    <ul class="progress__buckets" aria-label="地区分类计数">
      <li
        v-for="bucket in PROGRESS_BUCKETS"
        :key="bucket.key"
        class="progress__bucket"
        :class="{ 'progress__bucket--zero': count(bucket.key) === 0 }"
      >
        <span>{{ bucket.label }}</span>
        <strong class="number">{{ count(bucket.key) }}</strong>
      </li>
    </ul>

    <p v-if="task.queue_position" class="hint">排队中，前面还有 {{ task.queue_position }} 个任务。</p>
    <p v-if="task.retry_after_seconds" class="hint hint--warning" aria-live="polite">
      上游限流，约 {{ task.retry_after_seconds }} 秒后重试。
    </p>
    <p v-if="task.progress.retry_wait" class="hint">有 {{ task.progress.retry_wait }} 个地区在退避等待。</p>
    <p v-if="pollError" class="hint hint--danger" role="alert">进度暂时取不到：{{ describeError(pollError) }}，会自动重试。</p>
    <p v-if="task.status === 'INTERRUPTED'" class="hint">
      服务重启时这个任务被中断。可以重试没完成的地区，原任务保留。
    </p>
    <p v-if="task.result_status === 'NO_COMPARABLE_PRICES'" class="hint">
      所选地区都确认不可用，没有有效价格。
    </p>

    <div v-if="$slots.actions" class="progress__actions">
      <slot name="actions" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'

import type { TaskView } from '~/types/api'
import { describeError, type ApiError } from '~/utils/api'
import { PROGRESS_BUCKETS, UNFINISHED_TASK_STATUSES, taskStage, taskStatus } from '~/utils/labels'

const props = defineProps<{
  task: TaskView
  /** 应用名称（可得时）。 */
  appName?: string | null
  /** 轮询最近一次的错误；null 表示正常。 */
  pollError?: ApiError | null
}>()

const FINISHED_TEXT: Partial<Record<TaskView['status'], string>> = {
  SUCCEEDED: '任务已完成',
  PARTIAL_SUCCESS: '任务已完成，部分地区没有拿到结果',
  FAILED: '任务失败：没有地区拿到可比的价格',
  CANCELLED: '任务已取消，已完成的地区结果保留',
  INTERRUPTED: '任务被中断：服务重启时它还没有结束',
}

const heading = computed(() => props.appName ?? `App ${props.task.app_id}`)

const unfinished = computed(() => UNFINISHED_TASK_STATUSES.includes(props.task.status))

const stageText = computed(() => {
  if (unfinished.value) {
    return taskStage(props.task.stage) ?? (props.task.status === 'QUEUED' ? '排队中，等待调度' : '正在处理')
  }
  return FINISHED_TEXT[props.task.status] ?? taskStatus(props.task.status).text
})

const progressStatus = computed<'success' | 'exception' | undefined>(() => {
  if (unfinished.value) {
    return undefined
  }
  if (props.task.status === 'SUCCEEDED' || props.task.status === 'PARTIAL_SUCCESS') {
    return 'success'
  }
  return props.task.status === 'CANCELLED' ? undefined : 'exception'
})

function count(bucket: string): number {
  return (props.task.progress as unknown as Record<string, number>)[bucket] ?? 0
}

defineExpose({ stageText, unfinished })
</script>

<style scoped>
.progress__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-2);
}

.progress__heading {
  min-width: 0;
}

.progress__meta {
  margin: 0;
}

.progress__stage {
  font-size: 16px;
  margin: var(--space-3) 0 var(--space-2);
}

.progress__count {
  margin: var(--space-2) 0;
}

.progress__buckets {
  list-style: none;
  padding: 0;
  margin: 0 0 var(--space-2);
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-1) var(--space-4);
}

.progress__bucket {
  display: flex;
  gap: var(--space-1);
  font-size: 14px;
}

.progress__bucket--zero {
  color: var(--color-muted);
}

.hint {
  color: var(--color-muted);
  font-size: 13px;
  margin: var(--space-1) 0;
}

.hint--warning {
  color: var(--color-warning);
}

.hint--danger {
  color: var(--color-danger);
}

.progress__actions {
  margin-top: var(--space-3);
}
</style>
