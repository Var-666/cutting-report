<script setup lang="ts" generic="T extends object">
import type { PropType, VNode } from 'vue'
import type { DataTableBaseColumn, DataTableColumns, DataTableCreateRowProps, DataTableCreateSummary } from 'naive-ui'

import { computed, h, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { NButton, NDataTable, NPagination } from 'naive-ui'

const props = defineProps({
  items: { type: Array as PropType<T[]>, default: () => [] },
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 10 },
  loading: Boolean,
  autoFit: { type: Boolean, default: true },
  paginate: { type: Boolean, default: true },
  columns: { type: Array as PropType<readonly DataTableBaseColumn<T>[]>, required: true },
  rowKey: { type: Function as PropType<(row: T) => string | number>, required: true },
  rowClassName: { type: Function as PropType<(row: T, index: number) => string> },
  rowProps: { type: Function as PropType<DataTableCreateRowProps<T>> },
  summary: Boolean,
  flexHeight: Boolean,
  maxHeight: { type: Number as PropType<number | null>, default: 540 },
})
const emit = defineEmits<{ page: [page: number] }>()
const slots = defineSlots<{
  [name in `c${number}`]?: (props: { row: T; index: number }) => VNode[]
} & {
  [name in `header-c${number}` | `summary-c${number}`]?: () => VNode[]
} & { empty?: () => VNode[] }>()
const root = ref<HTMLElement>()
const fittedWidths = shallowRef<Partial<Record<string, number>>>({})
const controlWidths = shallowRef<Partial<Record<string, number>>>({})
const resizedWidths = shallowRef<Partial<Record<string, number>>>({})
const containerWidth = ref(0)
const rowRevision = ref(0)
// Naive's opened tooltip can retain its old trigger slot when a row is replaced.
watch(() => props.items, () => { rowRevision.value += 1 })
function updateContainerWidth() {
  const width = root.value?.clientWidth
  if (width && !props.loading) containerWidth.value = Math.max(0, width - 2)
}
let pendingFit = false
function fitColumns() {
  if (!props.autoFit || !root.value) return
  pendingFit = props.loading
  if (pendingFit) return
  const controls = new Set<HTMLElement>()
  const contents = root.value.querySelectorAll<HTMLElement>('[data-fit-column]')
  for (const content of contents) {
    const interactive = content.querySelector('button, a[href], input, select, textarea, [role="checkbox"], [role="combobox"]')
    if (interactive) controls.add(content)
    if (!content.classList.contains('app-report-table-cell--controls')) continue
    content.classList.toggle('app-report-table-cell--text', !interactive)
    const title = interactive ? '' : content.textContent.trim()
    if (content.title !== title) content.title = title
  }
  updateContainerWidth()
  const widths: Record<string, number> = {}
  const minimums: Record<string, number> = {}
  for (const content of contents) {
    const cell = content.closest('td,th')
    if (!cell) continue
    const style = getComputedStyle(cell)
    const key = content.dataset.fitColumn!
    const hasControls = controls.has(content)
    const width = Math.ceil(content.getBoundingClientRect().width + parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) + 2)
    widths[key] = Math.max(widths[key] || 0, hasControls ? width : Math.min(360, width))
    if (hasControls) minimums[key] = Math.max(minimums[key] || 0, width)
  }
  if (JSON.stringify(widths) !== JSON.stringify(fittedWidths.value)) fittedWidths.value = widths
  if (JSON.stringify(minimums) !== JSON.stringify(controlWidths.value)) controlWidths.value = minimums
}
// Slot text and actions can change without a new items array. Ignore pagination,
// resize handles and the styles written by the table's own width calculation.
function changesCell(record: MutationRecord) {
  const target = record.target instanceof Element ? record.target : record.target.parentElement
  if (target?.closest('[data-fit-column]')) return true
  if (record.type !== 'childList') return false
  return [...record.addedNodes, ...record.removedNodes].some(node =>
    node instanceof Element && (node.matches('[data-fit-column]') || node.querySelector('[data-fit-column]')))
}
let contentObserver: MutationObserver | undefined
let observer: ResizeObserver | undefined
onMounted(() => {
  fitColumns()
  if (props.autoFit && root.value) {
    observer = new ResizeObserver(updateContainerWidth)
    observer.observe(root.value)
    contentObserver = new MutationObserver(records => {
      if (records.some(changesCell)) fitColumns()
    })
    contentObserver.observe(root.value, { childList: true, characterData: true, subtree: true })
  }
})
watch(() => props.loading, loading => {
  if (loading || !props.autoFit) return
  if (pendingFit) fitColumns()
  else updateContainerWidth()
}, { flush: 'post' })
onBeforeUnmount(() => {
  observer?.disconnect()
  contentObserver?.disconnect()
})
function rememberColumnWidth(_width: number, width: number, column: DataTableBaseColumn) {
  if (props.autoFit) resizedWidths.value = { ...resizedWidths.value, [column.key]: width }
}
function resizeFromKeyboard(event: KeyboardEvent, column: DataTableBaseColumn, width: number) {
  if (props.loading || event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  event.stopPropagation()
  const delta = event.key === 'ArrowLeft' ? -16 : 16
  const next = Math.max(Number(column.minWidth ?? 40), width + delta)
  if (next !== width) rememberColumnWidth(width, next, column)
}

const columns = computed<DataTableColumns<T>>(() => {
  const fitted = props.columns.map(column => {
    const ellipsis = typeof column.ellipsis === 'object' ? column.ellipsis : {}
    const header = slots[`header-${column.key}` as `header-c${number}`]
    const cell = slots[column.key as `c${number}`]
    return {
      resizable: true,
      ellipsisComponent: 'performant-ellipsis' as const,
      ...column,
      className: [column.className, resizedWidths.value[column.key] ? 'app-report-table-column--resized' : ''].filter(Boolean).join(' '),
      ellipsis: column.ellipsis === false || column.ellipsis === true ? column.ellipsis : {
        ...ellipsis,
        tooltip: ellipsis.tooltip === false ? false : {
          key: rowRevision.value,
          style: { maxWidth: 'min(640px, var(--overlay-width-limit))', whiteSpace: 'normal', overflowWrap: 'anywhere' },
          ...(typeof ellipsis.tooltip === 'object' ? ellipsis.tooltip : {}),
        },
      },
      ...(props.autoFit ? {
        width: Math.max(resizedWidths.value[column.key] ?? fittedWidths.value[column.key] ?? 80, controlWidths.value[column.key] || 0),
        minWidth: controlWidths.value[column.key] || 40,
        maxWidth: undefined,
      } : {}),
      titleAlign: column.align || 'left',
      title: props.autoFit ? (titleColumn: DataTableBaseColumn) => {
        const label = header?.() ?? (typeof column.title === 'function' ? column.title(titleColumn) : column.title)
        const content = h('span', { 'data-fit-column': column.key }, label ?? undefined)
        if (column.resizable === false) return content
        const width = Math.round(Number(titleColumn.width))
        return [content, h('span', {
          class: 'app-report-resize-keyboard',
          role: 'separator',
          tabindex: props.loading ? -1 : 0,
          'aria-label': typeof column.title === 'string' ? `调整${column.title}列宽` : '调整列宽',
          'aria-orientation': 'vertical',
          'aria-valuemin': Number(titleColumn.minWidth ?? 40),
          'aria-valuemax': Math.max(width, containerWidth.value, 360),
          'aria-valuenow': width,
          'aria-valuetext': `${width} 像素`,
          onKeydown: (event: KeyboardEvent) => resizeFromKeyboard(event, titleColumn, width),
        })]
      } : header ? () => header() : column.title,
      render: cell || column.render ? (row: T, index: number) => h('span', {
        class: ['app-report-table-cell', { 'app-report-table-cell--controls': column.ellipsis === false }],
        'data-fit-column': props.autoFit ? column.key : undefined,
      }, cell?.({ row, index }) ?? column.render?.(row, index) ?? undefined) : column.render,
    }
  })
  if (!props.autoFit) return fitted
  const total = fitted.reduce((sum, column) => sum + Number(column.width), 0)
  const remaining = Math.max(0, containerWidth.value - total)
  const automaticWidth = fitted.reduce((sum, column) => sum + (resizedWidths.value[column.key] ? 0 : Number(column.width)), 0)
  return fitted.map(column => ({
    ...column,
    width: Number(column.width) + (resizedWidths.value[column.key] || !automaticWidth ? 0 : remaining * Number(column.width) / automaticWidth),
  }))
})
const tableWidth = computed(() => columns.value.reduce((sum, column) => sum + Number(column.width ?? column.minWidth ?? 128), 0))
const createSummary: DataTableCreateSummary<T> = () => [Object.fromEntries(columns.value.map(column => {
  const key = 'key' in column ? column.key : ''
  return [key, { value: h('span', { class: 'app-report-table-cell', 'data-fit-column': props.autoFit ? key : undefined }, slots[`summary-${key}` as `summary-c${number}`]?.()) }]
}))]
</script>
<template>
  <div ref="root" role="group" class="app-report-table" :class="{ 'app-report-table--flex': flexHeight, 'app-report-table--auto-fit': autoFit }" :aria-busy="loading">
    <NDataTable table-layout="fixed" remote size="small" :columns="columns" :data="items" :row-key="rowKey" :row-class-name="rowClassName" :row-props="rowProps" :summary="summary ? createSummary : undefined" :loading="loading" :scroll-x="tableWidth" :max-height="flexHeight ? undefined : maxHeight ?? undefined" :flex-height="flexHeight" :single-line="false" :pagination="false" @unstable-column-resize="rememberColumnWidth"><template #empty><slot name="empty">暂无数据</slot></template></NDataTable>
    <div v-if="paginate" class="app-report-pagination"><span>共 {{ total }} 条</span><NPagination :page="page" :page-size="pageSize" :item-count="total" :page-slot="5" :disabled="loading" @update:page="emit('page', $event)">
      <template #prev><NButton class="pagination-control" text attr-type="button" aria-label="上一页" :disabled="loading || page <= 1">‹</NButton></template>
      <template #next><NButton class="pagination-control" text attr-type="button" aria-label="下一页" :disabled="loading || page >= Math.max(1, Math.ceil(total / pageSize))">›</NButton></template>
      <template #label="{ type, node, active }"><NButton class="pagination-control" text attr-type="button" :aria-label="type === 'page' ? `第 ${node} 页` : type === 'fast-forward' ? '向后翻页' : '向前翻页'" :aria-current="type === 'page' && active ? 'page' : undefined" :disabled="loading">{{ type === 'page' ? node : '…' }}</NButton></template>
    </NPagination></div>
  </div>
</template>
<style scoped>
:deep(.n-data-table-td),:deep(.n-data-table-th){white-space:nowrap}
:deep(.app-report-table-cell){display:inline-flex;align-items:center;gap:var(--space-2);vertical-align:middle;white-space:nowrap}
:deep(.app-report-table-cell--controls){max-width:100%}
.app-report-table--auto-fit :deep([data-fit-column]){display:inline-flex;width:max-content;max-width:none}
.app-report-table--auto-fit :deep(.app-report-table-cell--text){display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis}
.app-report-table--auto-fit :deep(td:not(.app-report-table-column--resized) .app-report-table-cell--text),
.app-report-table--auto-fit :deep(td:not(.app-report-table-column--resized) .n-ellipsis){max-width:min(100%,330px)}
.app-report-table{width:100%;min-width:0}.app-report-table--flex{height:100%;display:flex;flex-direction:column}.app-report-table--flex :deep(.n-data-table){flex:1;min-height:0}.pagination-control{width:100%;height:100%;min-width:0;padding:0}.pagination-control:focus-visible{outline:var(--focus-ring-width) solid rgb(var(--primary-color));outline-offset:var(--focus-ring-offset)}:deep(.n-data-table-tr.selected .n-data-table-td){background:color-mix(in srgb, rgb(var(--primary-color)) 8%, var(--n-td-color))}:deep(.n-data-table-tr.invalid .n-data-table-td){background:color-mix(in srgb, rgb(var(--error-color)) 8%, var(--n-td-color))}
.app-report-pagination{display:flex;align-items:center;justify-content:space-between;gap:var(--space-2) var(--space-3);min-height:48px;padding:var(--space-2) var(--space-4);flex-wrap:wrap;color:var(--text-color-2);font-size:var(--font-auxiliary)}
.app-report-pagination :deep(.n-pagination){min-width:0;flex-wrap:wrap}
:deep(.app-report-resize-keyboard){position:absolute;inset-block:var(--space-1);inset-inline-end:var(--space-1);width:6px;border-radius:var(--focus-radius);opacity:0;pointer-events:none}
:deep(.app-report-resize-keyboard:focus-visible){opacity:1;outline:var(--focus-ring-width) solid rgb(var(--primary-color));background:rgb(var(--primary-color) / .18)}
:deep(.n-data-table-td){height:var(--table-row-height);font-size:var(--font-auxiliary);font-variant-numeric:tabular-nums;vertical-align:middle;padding:var(--table-cell-padding);border-right-color:color-mix(in srgb, var(--n-merged-border-color) 35%, transparent);}:deep(.n-data-table-th){font-size:var(--font-table-head);vertical-align:middle;padding:var(--table-cell-padding);border-right-color:color-mix(in srgb, var(--n-merged-border-color) 35%, transparent);}:deep(.n-data-table-td--summary){position:sticky;bottom:0;z-index:2;background:var(--n-td-color);font-weight:600}:deep(.n-data-table-td--summary.n-data-table-td--fixed-left){z-index:3}@media(max-width:600px){.app-report-table.welding-table-wrap :deep(.n-data-table-td--fixed-left),.app-report-table.welding-table-wrap :deep(.n-data-table-th--fixed-left){position:static!important}.app-report-table :deep(.n-data-table-td--fixed-right),.app-report-table :deep(.n-data-table-th--fixed-right){position:static!important}}
</style>
