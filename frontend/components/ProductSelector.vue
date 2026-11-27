<template>
  <el-select
    :model-value="modelValue"
    class="product"
    filterable
    placeholder="选择商品"
    aria-label="标准商品"
    :loading="loading"
    @update:model-value="emit('update:modelValue', String($event))"
  >
    <el-option
      v-for="product in products"
      :key="product.id"
      :value="product.id"
      :label="product.name"
    >
      <span>{{ product.name }}</span>
      <span class="product__meta">
        可比较 {{ product.comparable_regions }} 个地区 · {{ matchMethod(product.match_method) }}
      </span>
    </el-option>
    <template #empty>
      <p class="product__empty">没有归并出任何标准商品</p>
    </template>
  </el-select>
</template>

<script setup lang="ts">
import type { ProductView } from '~/types/api'
import { matchMethod } from '~/utils/labels'

withDefaults(
  defineProps<{
    products: ProductView[]
    modelValue: string
    loading?: boolean
  }>(),
  { loading: false }
)

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
</script>

<style scoped>
.product {
  width: 100%;
}

.product__meta {
  float: right;
  color: var(--color-muted);
  font-size: 12px;
}

.product__empty {
  padding: var(--space-3);
  text-align: center;
  color: var(--color-muted);
}
</style>
