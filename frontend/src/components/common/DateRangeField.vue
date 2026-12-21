<script setup lang="ts">
import { Input } from '@/components/ui/input'
const props = defineProps<{ modelValue: [string, string] | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: [string, string] | null] }>()
function update(index: 0 | 1, value: string | number) {
  const range: [string, string] = props.modelValue ? [...props.modelValue] : ['', '']
  range[index] = String(value)
  emit('update:modelValue', range[0] || range[1] ? range : null)
}
</script>
<template>
  <div class="flex min-w-0 items-center gap-2">
    <Input :model-value="modelValue?.[0] ?? ''" type="date" aria-label="开始日期" @update:model-value="update(0, $event)" />
    <span>至</span>
    <Input :model-value="modelValue?.[1] ?? ''" type="date" aria-label="结束日期" @update:model-value="update(1, $event)" />
  </div>
</template>
