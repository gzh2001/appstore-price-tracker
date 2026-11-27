<template>
  <el-select
    :model-value="modelValue"
    class="currency"
    filterable
    aria-label="目标货币"
    placeholder="选择目标货币"
    :disabled="disabled"
    @update:model-value="emit('update:modelValue', String($event))"
  >
    <el-option v-for="code in currencies" :key="code" :label="code" :value="code" />
  </el-select>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    currencies: readonly string[]
    modelValue: string
    disabled?: boolean
  }>(),
  { disabled: false }
)

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
</script>
