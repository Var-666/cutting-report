<script setup lang="ts">
import { Input } from '@/components/ui/input'

defineProps<{ modelValue?: number | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: number | null] }>()
</script>
<template>
  <Input type="number" class="number-field" :model-value="modelValue ?? ''"
    @update:model-value="emit('update:modelValue', $event === '' ? null : Number($event))" />
</template>
