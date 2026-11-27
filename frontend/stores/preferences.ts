/**
 * 跨页面要留的偏好：默认地区与目标货币。存在浏览器本地，不含敏感信息。
 */

import { defineStore } from 'pinia'
import { ref, watch } from 'vue'

const KEY = 'apt:preferences'

interface Saved {
  defaultRegions?: string[]
  targetCurrency?: string | null
}

function load(): Saved {
  if (typeof localStorage === 'undefined') {
    return {}
  }
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    return parsed && typeof parsed === 'object' ? (parsed as Saved) : {}
  } catch {
    return {}
  }
}

export const usePreferencesStore = defineStore('preferences', () => {
  const saved = load()
  const defaultRegions = ref<string[]>(saved.defaultRegions ?? [])
  const targetCurrency = ref<string | null>(saved.targetCurrency ?? null)

  watch(
    [defaultRegions, targetCurrency],
    () => {
      const data: Saved = { defaultRegions: defaultRegions.value, targetCurrency: targetCurrency.value }
      localStorage.setItem(KEY, JSON.stringify(data))
    },
    { deep: true }
  )

  return { defaultRegions, targetCurrency }
})
