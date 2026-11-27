import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, test } from 'vitest'

import { usePreferencesStore } from '~/stores/preferences'
import { useTasksStore } from '~/stores/tasks'

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('偏好', () => {
  test('默认没有地区与货币，改了就存进本地', async () => {
    const preferences = usePreferencesStore()

    expect(preferences.defaultRegions).toEqual([])
    expect(preferences.targetCurrency).toBeNull()

    preferences.defaultRegions = ['us', 'jp']
    preferences.targetCurrency = 'USD'
    await nextTick() // 写入本地存储是在 watchers 里做的

    expect(JSON.parse(localStorage.getItem('apt:preferences') ?? '{}')).toEqual({
      defaultRegions: ['us', 'jp'],
      targetCurrency: 'USD',
    })
  })

  test('下次打开还是上次的偏好', () => {
    localStorage.setItem('apt:preferences', JSON.stringify({ defaultRegions: ['tr'], targetCurrency: 'EUR' }))

    const preferences = usePreferencesStore()

    expect(preferences.defaultRegions).toEqual(['tr'])
    expect(preferences.targetCurrency).toBe('EUR')
  })

  test('本地存储坏了也不会崩', () => {
    localStorage.setItem('apt:preferences', '{not json')

    expect(usePreferencesStore().defaultRegions).toEqual([])
  })
})

describe('最近查询', () => {
  test('新来的排在最前，同一个任务不重复，最多留 20 个', () => {
    const tasks = useTasksStore()

    for (let index = 1; index <= 25; index++) {
      tasks.remember(`task_${index}`)
    }
    tasks.remember('task_25') // 已经在最前

    expect(tasks.recentIds[0]).toBe('task_25')
    expect(tasks.recentIds).toHaveLength(20)
    expect(tasks.recentIds).not.toContain('task_1')
    expect(JSON.parse(localStorage.getItem('apt:recentTasks') ?? '[]')[0]).toBe('task_25')
  })

  test('忘掉一个任务', () => {
    const tasks = useTasksStore()
    tasks.remember('a')
    tasks.remember('b')

    tasks.forget('a')

    expect(tasks.recentIds).toEqual(['b'])
    expect(JSON.parse(localStorage.getItem('apt:recentTasks') ?? '[]')).toEqual(['b'])
  })

  test('读回来的时候丢掉不是字符串的东西', () => {
    localStorage.setItem('apt:recentTasks', JSON.stringify(['a', 3, null, 'b']))

    expect(useTasksStore().recentIds).toEqual(['a', 'b'])
  })
})
