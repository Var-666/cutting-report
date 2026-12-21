<script setup lang="ts" generic="T extends string | number | boolean = string">
import type { ChangeEvent } from '@/types/api'
import { computed, onDeactivated, ref, useSlots, watch } from 'vue'
import { Select, SelectTrigger, SelectContent, SelectItem, SelectValue } from '@/components/ui/select'
import { selectOptions } from '@/utils/selectOptions'

defineOptions({ inheritAttrs: false })
const props = withDefaults(defineProps<{
  modelModifiers?: { number?: boolean; trim?: boolean; lazy?: boolean }
  value?: T
  modelValue?: T
  disabled?: boolean
  consistentMenuWidth?: boolean
  required?: boolean
  id?: string
  name?: string
}>(), { consistentMenuWidth: true })
const emit = defineEmits<{ 'update:modelValue': [value: T]; change: [event: ChangeEvent<T>] }>()
const slots = useSlots()
const open = ref(false)
const invalid = ref(false)
const control = ref<InstanceType<typeof SelectTrigger>>()
const options = computed(() => selectOptions(slots.default?.() || []))
const currentValue = computed(() => props.modelValue !== undefined ? props.modelValue : props.value)
const selected = computed(() => options.value.find(item => String(item.sourceValue) === String(currentValue.value)) ?? options.value.at(0))

function choose(index: unknown) {
  if (typeof index !== 'number') return
  const value = options.value[index].sourceValue as T
  invalid.value = false
  emit('update:modelValue', value)
  emit('change', { target: { value }, value })
}
function handleInvalid() {
  invalid.value = true
  control.value?.$el.focus()
}
watch(currentValue, () => { invalid.value = false })
watch(() => props.disabled, disabled => { if (disabled) open.value = false })
onDeactivated(() => { open.value = false })
</script>

<template>
  <div class="app-select" :class="$attrs.class" :style="$attrs.style">
    <Select v-model:open="open" :model-value="selected?.value" :disabled="disabled" @update:model-value="choose">
      <SelectTrigger ref="control" :id="id" class="w-full min-w-0" :title="($attrs.title as string) || selected?.label" :aria-label="$attrs['aria-label'] as string"
        :aria-labelledby="$attrs['aria-labelledby'] as string" :aria-describedby="$attrs['aria-describedby'] as string"
        :aria-invalid="invalid" :aria-required="required">
        <SelectValue class="truncate">{{ selected?.label }}</SelectValue>
      </SelectTrigger>
      <SelectContent :class="consistentMenuWidth && 'w-(--reka-select-trigger-width)'">
        <SelectItem v-for="option in options" :key="option.value" :value="option.value" :disabled="option.disabled">{{ option.label }}</SelectItem>
      </SelectContent>
    </Select>
    <select class="app-control-native" :name="name" :value="currentValue" :required="required" :disabled="disabled" tabindex="-1" aria-hidden="true" @invalid.prevent="handleInvalid"><slot /></select>
  </div>
</template>
