<script setup lang="ts">
import { computed, onDeactivated, ref, watch } from 'vue'
import { parseDate } from '@internationalized/date'
import { CalendarDays } from '@lucide/vue'
import type { ChangeEvent } from '@/types/api'
import { Calendar } from '@/components/ui/calendar'
import { Button } from '@/components/ui/button'
import { Popover, PopoverTrigger, PopoverContent } from '@/components/ui/popover'
import { Input } from '@/components/ui/input'
import { formatChineseDate } from '@/utils/dateDisplay'

defineOptions({ inheritAttrs: false })
const props = withDefaults(defineProps<{
  modelValue?: string; mode?: 'date' | 'month'; disabled?: boolean; required?: boolean
  id?: string; name?: string; min?: string; max?: string
}>(), { mode: 'date', modelValue: '' })
const emit = defineEmits<{ 'update:modelValue': [value: string]; change: [event: ChangeEvent] }>()
const open = defineModel<boolean>('open', { default: false })
const control = ref<InstanceType<typeof Button>>()
const invalid = ref(false)
const date = computed(() => props.modelValue ? parseDate(props.modelValue) : undefined)
function commit(value: string) {
  open.value = false
  invalid.value = false
  emit('update:modelValue', value)
  emit('change', { target: { value }, value })
}
function focus() { control.value?.$el.focus() }
defineExpose({ focus })
watch(() => props.modelValue, () => { invalid.value = false })
watch(() => props.disabled, disabled => { if (disabled) open.value = false })
onDeactivated(() => { open.value = false })
</script>
<template>
  <div class="app-date-picker" :class="$attrs.class" :style="$attrs.style">
    <Input v-if="mode === 'month'" v-bind="$attrs" :id="id" type="month" :model-value="modelValue" :name="name"
      :required="required" :disabled="disabled" :min="min" :max="max" @update:model-value="commit(String($event))" />
    <template v-else>
      <Popover v-model:open="open">
        <PopoverTrigger as-child>
          <Button ref="control" :id="id" variant="outline" class="w-full justify-start font-normal" :disabled="disabled"
            :aria-label="$attrs['aria-label'] as string" :aria-invalid="invalid"><CalendarDays />{{ modelValue ? formatChineseDate(modelValue) : '选择日期' }}</Button>
        </PopoverTrigger>
        <PopoverContent class="w-auto rounded-xl p-0 shadow-lg" align="start" :side-offset="6" :collision-padding="8" @open-auto-focus.prevent>
          <Calendar :calendar-label="($attrs['aria-label'] as string) || '选择日期'" :model-value="date" :default-placeholder="date"
            :min-value="min ? parseDate(min) : undefined" :max-value="max ? parseDate(max) : undefined"
            initial-focus prevent-deselect layout="month-and-year" @update:model-value="value => { if (value && !Array.isArray(value)) commit(value.toString()) }" />
          <Button v-if="!required" variant="ghost" class="w-full" @click="commit('')">清空</Button>
        </PopoverContent>
      </Popover>
      <input class="app-control-native" type="date" :name="name" :value="modelValue" :required="required" :disabled="disabled" :min="min" :max="max" tabindex="-1" aria-hidden="true" @invalid.prevent="invalid = true; focus()" />
    </template>
  </div>
</template>
