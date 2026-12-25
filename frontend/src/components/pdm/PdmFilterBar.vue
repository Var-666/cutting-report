<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { computed, shallowRef, useId } from 'vue'
import { Search } from '@lucide/vue'
import AppDatePicker from '@/components/common/AppDatePicker.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Button } from '@/components/ui/button'
import { ButtonGroup } from '@/components/ui/button-group'
import PdmMultiSelect from './PdmMultiSelect.vue'
import type { PdmBranchFilters, PdmDocumentKind, PdmFilterField, PdmFilterOptions, PdmFilters, PdmOption } from '../../utils/pdmFilters'
import { clonePdmFilters, pdmDocumentKinds, pdmFilterFields, pdmTypeOptions, validatePdmFilters } from '../../utils/pdmFilters'

const filters = defineModel<PdmFilters>({ required: true })
const props = defineProps<{
  kind: PdmDocumentKind
  options?: PdmFilterOptions
  projects?: PdmOption[]
  professions?: PdmOption[]
  busy?: boolean
  status?: 'loading' | 'ready' | 'error'
  error?: string
  querying: boolean
  visibleFields?: PdmFilterField[]
}>()
const emit = defineEmits<{ submit: [filters: PdmFilters]; scopeChange: [field: 'projects' | 'professions', branch: PdmBranchFilters]; retry: []; reset: [] }>()
const id = useId()
const validationError = shallowRef('')
const kindLabel = computed(() => pdmDocumentKinds.find(item => item.value === props.kind)?.label)
const fields = computed(() => pdmFilterFields[props.kind].filter(field => !props.visibleFields || props.visibleFields.includes(field.key)))
const canQuery = computed(() => !!props.options?.[props.kind])
const dates = [{ key: 'startDate', label: '开始时间' }, { key: 'endDate', label: '结束时间' }] as const

function fieldReady(field: PdmFilterField) {
  if (field === 'projects' || field === 'professions') return props[field] !== undefined || canQuery.value
  return field === 'types' || field === 'manufactory' || canQuery.value
}
function placeholder(field: PdmFilterField) {
  if (!fieldReady(field)) {
    if (props.status === 'error') return '选项加载失败'
    if (props.busy) return '正在加载'
  }
  if (field === 'projects') return '全部项目'
  return field === 'responsiblePeople' && filters.value[props.kind].responsiblePeople !== null ? '未选择负责人' : '全部'
}
function optionsFor(field: PdmFilterField): PdmOption[] {
  if (field === 'projects' || field === 'professions') return props[field] ?? props.options?.[props.kind]?.[field] ?? []
  if (field === 'types') return pdmTypeOptions[props.kind]
  if (field === 'manufactory') return [{ value: '是', label: '是' }, { value: '否', label: '否' }]
  return props.options?.[props.kind]?.[field === 'responsiblePeople' ? 'responsible_people' : field] || []
}
function setField(field: PdmFilterField, values: string[] | null) {
  const next = clonePdmFilters(filters.value)
  const branch = next[props.kind]
  if (field === 'responsiblePeople') branch.responsiblePeople = values
  else branch[field] = values ?? []
  if (field === 'types' || field === 'projects') {
    for (const key of ['levels', 'areas', 'manufactory', 'batches', 'classifications', 'weights'] as const) branch[key] = []
    branch.responsiblePeople = null
  }
  filters.value = next
  if (field === 'projects' || field === 'professions') emit('scopeChange', field, branch)
}
function setDate(key: 'startDate' | 'endDate', value: string) {
  filters.value = { ...filters.value, [key]: value }
  validationError.value = ''
}
function submit() {
  if (!canQuery.value || props.querying) return
  validationError.value = validatePdmFilters(filters.value)
  if (!validationError.value) emit('submit', clonePdmFilters(filters.value))
}
function reset() {
  validationError.value = ''
  emit('reset')
}
</script>

<template>
  <form class="pdm-filters" :class="{
    'pdm-filters--overview': filters.groupBy === 'summary',
    'pdm-filters--drawing': filters.groupBy === 'summary' && kind === 'drawing',
    'pdm-filters--profession-projects': filters.groupBy === 'profession',
  }"
    :aria-busy="status === 'loading'" @submit.prevent="submit">
    <Field v-for="date in dates" :key="date.key">
      <FieldLabel :for="`${id}-${date.key}`">{{ date.label }}</FieldLabel>
      <AppDatePicker :id="`${id}-${date.key}`" :aria-label="date.label" :model-value="filters[date.key]" required
        @update:model-value="setDate(date.key, $event)" />
    </Field>
    <Field v-for="field in fields" :key="field.key">
      <FieldLabel :for="`${id}-${kind}-${field.key}`">{{ field.label }}</FieldLabel>
      <PdmMultiSelect :project-picker="field.key === 'projects'"
        :list-class="field.key === 'responsiblePeople' ? 'min-w-36 [&_[data-slot=combobox-viewport]]:max-h-84' : undefined"
        :model-value="filters[kind][field.key] ?? []" :options="optionsFor(field.key)"
        :disabled="!fieldReady(field.key)" :placeholder="placeholder(field.key)"
        :id="`${id}-${kind}-${field.key}`" :label="`${kindLabel}${field.label}`"
        @update:model-value="values => setField(field.key, values)">
        <template #empty>当前范围暂无可选项</template>
        <template #action>
          <ButtonGroup :aria-label="`${field.label}批量选择`" class="w-full shrink-0 justify-between border-t bg-muted/30 p-1">
            <Button size="xs" variant="ghost" class="text-xs text-muted-foreground" @click="setField(field.key, field.key === 'responsiblePeople' ? null : optionsFor(field.key).map(item => item.value))">全选</Button>
            <Button size="xs" variant="ghost" class="text-xs text-muted-foreground" @click="setField(field.key, [])">清空</Button>
          </ButtonGroup>
        </template>
      </PdmMultiSelect>
    </Field>
    <div class="pdm-filters__actions flex items-center gap-2">
      <Button type="submit" :disabled="!canQuery" :loading="querying"><Search v-if="!querying" />查询</Button>
      <Button variant="ghost" class="px-2 text-muted-foreground" :disabled="querying" @click="reset">重置</Button>
    </div>
    <FeedbackAlert v-if="status === 'error'" class="col-span-full" severity="error" title="筛选选项加载失败">
      <span>{{ error }}</span><Button variant="link" @click="emit('retry')">重试</Button>
    </FeedbackAlert>
    <p v-if="validationError" class="col-span-full text-sm text-destructive" role="alert">{{ validationError }}</p>
  </form>
</template>

<style scoped>
.pdm-filters {
  display: grid;
  grid-template-columns: repeat(2, 11rem) repeat(4, minmax(0, 9.75rem)) max-content;
  justify-content: center;
  align-items: end;
  gap: .75rem;
  padding: 1rem 1.25rem;
  background: color-mix(in srgb, var(--muted) 38%, var(--card));
  border-block: 1px solid var(--border);
}
.pdm-filters label {
  color: var(--muted-foreground);
  font-size: .75rem;
  line-height: 1rem;
  font-weight: 500;
}
.pdm-filters :deep(.app-date-picker) { width: 100%; min-width: 0; }
.pdm-filters--overview { grid-template-columns: repeat(5, minmax(0, 11rem)); }
.pdm-filters--drawing { grid-template-columns: repeat(6, minmax(0, 11rem)); }
.pdm-filters--profession-projects { grid-template-columns: repeat(2, 11rem) minmax(10rem, 12rem) repeat(4, minmax(0, 9rem)) max-content; }
@container pdm-selection (max-width: 67rem) {
  .pdm-filters--overview { grid-template-columns: repeat(4, minmax(0, 12rem)); }
  .pdm-filters--overview .pdm-filters__actions { grid-column-end: -1; }
}
@container pdm-selection (max-width: 59rem) {
  .pdm-filters { grid-template-columns: repeat(4, minmax(0, 12rem)); }
  .pdm-filters__actions { grid-column-end: -1; }
}
@container pdm-selection (max-width: 50rem) {
  .pdm-filters { grid-template-columns: repeat(2, minmax(0, 12rem)); }
}
@container pdm-selection (min-width: 45rem) and (max-width: 67rem) {
  .pdm-filters--profession-projects { grid-template-columns: repeat(2, 11rem) minmax(9rem, 12rem) minmax(8.5rem, 11rem); }
}
</style>
