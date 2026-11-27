/**
 * 最近查询：只记任务的标识，详情每次从接口取；任务在服务端不存在了就从记录里去掉。
 */

import { defineStore } from 'pinia'
import { ref } from 'vue'

const KEY = 'apt:recentTasks'
const LIMIT = 20

function load(): string[] {
  if (typeof localStorage === 'undefined') {
    return []
  }
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

export const useTasksStore = defineStore('tasks', () => {
  const recentIds = ref<string[]>(load())

  function persist(): void {
    localStorage.setItem(KEY, JSON.stringify(recentIds.value))
  }

  function remember(taskId: string): void {
    recentIds.value = [taskId, ...recentIds.value.filter((id) => id !== taskId)].slice(0, LIMIT)
    persist()
  }

  function forget(taskId: string): void {
    recentIds.value = recentIds.value.filter((id) => id !== taskId)
    persist()
  }

  return { recentIds, remember, forget }
})
