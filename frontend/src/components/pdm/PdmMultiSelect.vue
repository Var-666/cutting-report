<script setup lang="ts" generic="T extends string">
import { computed } from 'vue'
import { Check, ChevronsUpDown } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'

const props = defineProps<{
  options: readonly { label: string; value: T }[]
  modelValue: readonly T[]
  single?: boolean
  projectPicker?: boolean
  align?: 'start' | 'end'
  id: string; label: string; placeholder?: string; disabled?: boolean
}>()
const open = defineModel<boolean>('open', { default: false })
const emit = defineEmits<{ 'update:modelValue': [values: T[]] }>()
const selected = computed(() => new Set(props.modelValue))
const searchable = computed(() => props.projectPicker || props.options.length > 6)
const first = computed(() => props.options.find(item => item.value === props.modelValue[0])?.label ?? props.modelValue[0])
function onOutside(event: Event) {
  if (props.projectPicker && event.target instanceof Element && event.target.closest('[data-pdm-project-badges]')) {
    event.preventDefault()
  }
}
function toggle(value: T) {
  if (props.single) {
    emit('update:modelValue', [value])
    open.value = false
    return
  }
  emit('update:modelValue', selected.value.has(value) ? props.modelValue.filter(item => item !== value) : [...props.modelValue, value])
}
</script>
<template>
  <Popover v-model:open="open">
    <PopoverTrigger as-child>
      <Button :id="id" variant="outline" class="w-full min-w-0 justify-between font-normal" :title="first" :disabled="disabled" :aria-label="label">
        <span class="min-w-0 flex-1 truncate text-left">{{ first || placeholder || '请选择' }}</span>
        <span v-if="modelValue.length > 1" class="shrink-0 rounded bg-secondary px-1 text-xs text-secondary-foreground">+{{ modelValue.length - 1 }}</span>
        <ChevronsUpDown class="size-3.5 text-muted-foreground" />
      </Button>
    </PopoverTrigger>
    <PopoverContent :align="align ?? 'start'" :collision-padding="12"
      @interact-outside="onOutside"
      class="flex max-h-(--reka-popover-content-available-height) max-w-[calc(100vw-24px)] flex-col overflow-hidden rounded-lg p-0"
      :class="projectPicker ? 'w-[max(var(--reka-popover-trigger-width),17.5rem)]' : 'w-(--reka-popover-trigger-width)'">
      <Command :multiple="!single" :model-value="single ? modelValue[0] : [...modelValue]" class="min-h-0">
        <CommandInput v-if="searchable" class="h-8 min-w-0 border-0 p-0 text-[13px] shadow-none focus-visible:ring-0"
          :placeholder="projectPicker ? '搜索项目或船号' : '搜索选项'" :aria-label="'搜索' + label" />
        <p v-if="!options.length" class="p-3 text-center text-sm text-muted-foreground"><slot name="empty">暂无可选项</slot></p>
        <CommandEmpty v-else>没有匹配项</CommandEmpty>
        <CommandList class="min-h-0">
          <CommandGroup>
            <CommandItem v-for="option in options" :key="option.value" :value="option.value"
              class="min-h-8 cursor-pointer text-[13px] aria-selected:bg-primary/10 aria-selected:text-primary"
              @select.prevent="toggle(option.value)">
              <span class="min-w-0 flex-1 truncate" :title="option.label">{{ option.label }}</span>
              <Check v-if="selected.has(option.value)" class="size-3.5 text-primary" />
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </Command>
      <slot v-if="!single" name="action" />
    </PopoverContent>
  </Popover>
</template>
