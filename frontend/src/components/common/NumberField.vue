<script setup lang="ts">
import { NumberField, NumberFieldInput } from '@/components/ui/number-field'

defineOptions({ inheritAttrs: false })
const props = defineProps<{
  modelValue?: number | null
  min?: number
  max?: number
  step?: number
  disabled?: boolean
  id?: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: number | null] }>()

function update(value: number | null | undefined) {
  if ((value ?? null) !== (props.modelValue ?? null)) emit('update:modelValue', value ?? null)
}

// Keep form validity and live draft updates while typing, including empty fields.
function onInput(event: Event) {
  const input = event.target as HTMLInputElement
  update(input.value === '' ? null : input.valueAsNumber)
}
</script>

<template>
  <NumberField :id="id" class="number-field min-w-0" :model-value="modelValue ?? null" :disabled="disabled"
    :min="min" :max="max" :step="step" allow-invalid disable-wheel-change locale="en-US"
    :format-options="{ useGrouping: false, maximumFractionDigits: 20 }" @update:model-value="update">
    <!-- Native number inputs have no selection range. Let the browser edit the value
         before validation, since Reka's text pre-check would duplicate the decimal point. -->
    <NumberFieldInput v-bind="$attrs" type="number" :min="min" :max="max" :step="step" @beforeinput.capture.stop
      class="min-w-0 px-3 text-start shadow-xs dark:bg-input/30" @input="onInput" />
  </NumberField>
</template>
