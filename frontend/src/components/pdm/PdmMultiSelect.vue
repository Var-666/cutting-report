<script setup lang="ts" generic="T extends string">
import { computed, ref, watch } from 'vue'
import { Check, ChevronsUpDown } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Combobox, ComboboxAnchor, ComboboxEmpty, ComboboxInput, ComboboxItem, ComboboxItemIndicator, ComboboxList, ComboboxTrigger, ComboboxViewport } from '@/components/ui/combobox'
import { useSearchMatcher } from '@/composables/useSearchMatcher'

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
const search = ref('')
const matches = useSearchMatcher(() => search.value)
const filtered = computed(() => searchable.value && search.value
  ? props.options.filter(option => matches(option.label)) : props.options)
// An empty string is a valid PDM choice (未填写), so the combobox uses option objects.
const selection = computed(() => props.single
  ? props.options.find(option => option.value === props.modelValue[0])
  : props.options.filter(option => selected.value.has(option.value)))
watch(open, () => { search.value = '' })
const first = computed(() => props.options.find(item => item.value === props.modelValue[0])?.label ?? props.modelValue[0])
function onOutside(event: CustomEvent<{ originalEvent: Event }>) {
  if (props.projectPicker && event.target instanceof Element && event.target.closest('[data-pdm-project-badges]')) {
    event.preventDefault()
    // Keep focus in the search field while removing a pending project badge.
    if (event.detail.originalEvent.type === 'pointerdown') event.detail.originalEvent.preventDefault()
  }
}
function toggle(value: T) {
  search.value = ''
  if (props.single) {
    emit('update:modelValue', [value])
    open.value = false
    return
  }
  emit('update:modelValue', selected.value.has(value) ? props.modelValue.filter(item => item !== value) : [...props.modelValue, value])
}
</script>
<template>
  <Combobox v-model:open="open" :multiple="!single" :disabled="disabled" :model-value="selection" by="value" ignore-filter class="min-w-0">
    <ComboboxAnchor>
      <ComboboxTrigger as-child :aria-label="label">
        <Button :id="id" variant="outline" class="w-full min-w-0 justify-between font-normal" :title="first" :disabled="disabled">
          <span class="min-w-0 flex-1 truncate text-left">{{ first || placeholder || '请选择' }}</span>
          <span v-if="modelValue.length > 1" class="shrink-0 rounded bg-secondary px-1 text-xs text-secondary-foreground">+{{ modelValue.length - 1 }}</span>
          <ChevronsUpDown class="size-3.5 text-muted-foreground" />
        </Button>
      </ComboboxTrigger>
    </ComboboxAnchor>
    <ComboboxList :align="align ?? 'start'" :collision-padding="12" @interact-outside="onOutside"
      class="flex flex-col rounded-lg" :class="{ 'w-[max(var(--reka-combobox-trigger-width),17.5rem)]': projectPicker }">
      <ComboboxInput v-if="searchable" v-model="search" :display-value="() => ''"
        :placeholder="projectPicker ? '搜索项目或船号' : '搜索选项'" :aria-label="'搜索' + label" />
      <ComboboxEmpty role="status" class="p-3 text-muted-foreground">
        <slot v-if="!options.length" name="empty">暂无可选项</slot>
        <template v-else>没有匹配项</template>
      </ComboboxEmpty>
      <ComboboxViewport class="min-h-0 p-1 empty:hidden">
        <ComboboxItem v-for="option in filtered" :key="option.value" :value="option" :title="option.label"
          class="min-h-8 text-[13px] aria-selected:bg-primary/10 aria-selected:text-primary"
          @select.prevent="toggle(option.value)">
          <span class="min-w-0 flex-1 truncate">{{ option.label }}</span>
          <ComboboxItemIndicator><Check class="size-3.5 text-primary" /></ComboboxItemIndicator>
        </ComboboxItem>
      </ComboboxViewport>
      <slot v-if="!single" name="action" />
    </ComboboxList>
  </Combobox>
</template>
