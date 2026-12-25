<script setup lang="ts">
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'

const props = defineProps<{ options: readonly number[] }>()
const pageSize = defineModel<number>({ required: true })

function selectSize(value: unknown) {
  if (typeof value === 'number' && props.options.includes(value)) pageSize.value = value
}
</script>

<template>
  <NativeSelect :model-value="pageSize" aria-label="每页条数" class="h-8 py-0 text-xs" @update:model-value="selectSize">
    <NativeSelectOption v-for="size in options" :key="size" :value="size">{{ size }} 条 / 页</NativeSelectOption>
  </NativeSelect>
</template>
