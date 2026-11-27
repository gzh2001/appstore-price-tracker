<template>
  <el-tag :type="tagType" :effect="effect" size="small" disable-transitions>
    {{ shown.text }}
  </el-tag>
</template>

<script setup lang="ts">
import { computed } from 'vue'

import type { PriceStatusCode, RegionStatusCode, TaskStatusCode } from '~/types/api'
import { priceStatus, regionStatus, taskStatus, type Tone } from '~/utils/labels'

const props = defineProps<{
  kind: 'region' | 'price' | 'task'
  status: string
}>()

const TAG_TYPE: Record<Tone, 'success' | 'warning' | 'danger' | 'info' | 'primary'> = {
  success: 'success',
  warning: 'warning',
  danger: 'danger',
  primary: 'primary',
  info: 'info',
  muted: 'info',
  unavailable: 'info',
}

/** 进行中、不可用与已取消用浅色，其余用实色，颜色之外总有文字。 */
const PLAIN: readonly Tone[] = ['muted', 'unavailable', 'info', 'primary']

const shown = computed(() => {
  if (props.kind === 'region') {
    return regionStatus(props.status as RegionStatusCode)
  }
  if (props.kind === 'price') {
    return priceStatus(props.status as PriceStatusCode)
  }
  return taskStatus(props.status as TaskStatusCode)
})

const tagType = computed(() => TAG_TYPE[shown.value.tone])
const effect = computed(() => (PLAIN.includes(shown.value.tone) ? 'plain' : 'light'))
</script>
