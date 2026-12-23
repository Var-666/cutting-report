<script setup lang="ts" generic="T extends object">
import { Empty } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import type { PropType, VNode } from 'vue'
import type { ReportColumn, ReportRowProps } from '@/types/reportTable'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import AppPagination from './AppPagination.vue'
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { useMutationObserver, useResizeObserver } from '@vueuse/core'

const props = defineProps({
  items: { type: Array as PropType<T[]>, default: () => [] },
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 10 },
  loading: Boolean,
  autoFit: { type: Boolean, default: true },
  paginate: { type: Boolean, default: true },
  columns: { type: Array as PropType<readonly ReportColumn<T>[]>, required: true },
  rowKey: { type: Function as PropType<(row: T) => string | number>, required: true },
  rowClassName: { type: Function as PropType<(row: T, index: number) => string> },
  rowProps: { type: Function as PropType<ReportRowProps<T>> },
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
const visibleRange = computed(() => {
  const offset = (props.page - 1) * props.pageSize
  if (!props.items.length || props.total <= props.pageSize || offset >= props.total) return ''
  const last = Math.min(offset + props.items.length, props.total)
  return last === offset + 1 ? `第 ${last} 条 · ` : `${offset + 1}–${last} 条 · `
})
watch(() => props.page, () => {
  const scroller = root.value?.querySelector<HTMLElement>('[data-slot="table-container"]')
  if (scroller) scroller.scrollTop = 0
}, { flush: 'post' })

const fittedWidths = shallowRef<Partial<Record<string, number>>>({})
const controlWidths = shallowRef<Partial<Record<string, number>>>({})
const resizedWidths = shallowRef<Partial<Record<string, number>>>({})
const containerWidth = ref(0)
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
    content.classList.toggle('app-report-table-cell--controls', Boolean(interactive))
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
    const width = Math.ceil(Math.max(content.scrollWidth, content.getBoundingClientRect().width) + (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0) + 2)
    widths[key] = Math.max(widths[key] || 0, width)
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
onMounted(() => {
  fitColumns()
  if (!props.autoFit || !root.value) return
  useResizeObserver(root.value, fitColumns)
  useMutationObserver(root.value, records => {
    if (records.some(changesCell)) fitColumns()
  }, { childList: true, characterData: true, subtree: true })
})
watch(() => props.loading, loading => {
  if (loading || !props.autoFit) return
  if (pendingFit) fitColumns()
  else updateContainerWidth()
}, { flush: 'post' })
function rememberColumnWidth(width: number, column: ReportColumn<T>) {
  if (props.autoFit) resizedWidths.value = { ...resizedWidths.value, [column.key]: width }
}
function restoreColumn(column: ReportColumn<T>) {
  if (props.loading || resizedWidths.value[column.key] === undefined) return
  const widths = { ...resizedWidths.value }
  delete widths[column.key]
  resizedWidths.value = widths
  fitColumns()
}

function resizeFromKeyboard(event: KeyboardEvent, column: ReportColumn<T>, width: number) {
  if (props.loading || event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key === 'Home') {
    event.preventDefault()
    restoreColumn(column)
    return
  }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  event.stopPropagation()
  const delta = event.key === 'ArrowLeft' ? -16 : 16
  const next = Math.max(Number(column.minWidth ?? 40), width + delta)
  if (next !== width) rememberColumnWidth(next, column)
}

function startResize(event: PointerEvent, column: ReportColumn<T>, width: number) {
  if (props.loading || event.button !== 0) return
  const handle = event.currentTarget as HTMLElement
  handle.setPointerCapture(event.pointerId)
  handle.onpointermove = move => {
    rememberColumnWidth(Math.max(column.minWidth ?? 40, Math.round(width + move.clientX - event.clientX)), column)
  }
  handle.onlostpointercapture = () => { handle.onpointermove = null }
}

const columns = computed(() => {
  const fitted = props.columns.map(column => ({
    ...column,
    width: props.autoFit
      ? Math.max(resizedWidths.value[column.key] ?? fittedWidths.value[column.key] ?? 80, controlWidths.value[column.key] || 40)
      : column.width ?? column.minWidth ?? 128,
    minWidth: controlWidths.value[column.key] || 40,
  }))
  if (!props.autoFit) return fitted
  // 只有整页内容无法放下时才限制长文本，手动列宽和实际操作控件不参与压缩。
  const natural = fitted.reduce((sum, column) => sum + column.width, 0)
  if (!containerWidth.value || natural > containerWidth.value) {
    for (const column of fitted) {
      if (!resizedWidths.value[column.key]) {
        column.width = Math.min(column.width, Math.max(360, column.minWidth))
      }
    }
  }
  const total = fitted.reduce((sum, column) => sum + column.width, 0)
  const remaining = Math.max(0, containerWidth.value - total)
  const automaticWidth = fitted.reduce((sum, column) => sum + (resizedWidths.value[column.key] ? 0 : Number(column.width)), 0)
  return fitted.map(column => ({
    ...column,
    width: Number(column.width) + (resizedWidths.value[column.key] || !automaticWidth ? 0 : remaining * Number(column.width) / automaticWidth),
  }))
})
const tableWidth = computed(() => columns.value.reduce((sum, column) => sum + column.width, 0))
function RenderCell({ column, row, index }: { column: ReportColumn<T>; row: T; index: number }) {
  const slot = slots[column.key as `c${number}`]
  return slot ? slot({ row, index }) : column.render?.(row, index)
}
</script>

<template>
  <div ref="root" role="group" class="app-report-table relative min-w-0" :class="{ 'flex h-full flex-col': flexHeight }"
    :style="{ '--table-height': flexHeight || !maxHeight ? 'none' : maxHeight + 'px', '--table-width': tableWidth + 'px' }" :aria-busy="loading">
    <Table class="table-fixed leading-5 tabular-nums">
      <colgroup><col v-for="col in columns" :key="col.key" :style="{ width: col.width + 'px' }" /></colgroup>
      <TableHeader>
        <TableRow>
          <TableHead v-for="col in columns" :key="col.key" scope="col" :class="col.className" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key"><slot :name="`header-${col.key}` as `header-c${number}`">{{ col.title }}</slot></span>
            <span v-if="autoFit && col.resizable !== false" role="separator" :tabindex="loading ? -1 : 0" aria-orientation="vertical"
              :aria-label="`调整${col.title}列宽`" :aria-valuenow="Math.round(col.width)" :aria-valuemin="col.minWidth"
              :aria-valuemax="Math.max(Math.round(col.width), containerWidth, 360)"
              title="拖动或用左右键调整列宽，双击或按 Home 恢复" @dblclick="restoreColumn(col)"
              class="absolute inset-y-1 right-0 w-1.5 touch-none cursor-col-resize rounded-sm hover:bg-border focus-visible:bg-ring"
              @keydown="resizeFromKeyboard($event, col, Math.round(col.width))" @pointerdown.prevent="startResize($event, col, col.width)" />
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="(row, index) in items" :key="rowKey(row)" :class="rowClassName?.(row, index)" v-bind="rowProps?.(row, index)">
          <TableCell v-for="col in columns" :key="col.key" :class="col.className" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key"><RenderCell :column="col" :row="row" :index="index" /></span>
          </TableCell>
        </TableRow>
        <TableRow v-if="!items.length">
          <TableCell :colspan="columns.length" class="h-24 text-center text-muted-foreground">
            <span v-if="loading" role="status">正在加载…</span><Empty v-else class="gap-2 rounded-none p-0 md:p-0"><slot name="empty">暂无数据</slot></Empty>
          </TableCell>
        </TableRow>
      </TableBody>
      <tfoot v-if="summary">
        <TableRow>
          <TableCell v-for="col in columns" :key="col.key" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key"><slot :name="`summary-${col.key}` as `summary-c${number}`" /></span>
          </TableCell>
        </TableRow>
      </tfoot>
    </Table>
    <div v-if="loading && items.length" role="status" aria-label="正在加载" class="absolute inset-0 z-10 grid place-items-center bg-background/45">
      <span class="inline-flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm text-muted-foreground shadow-sm">
        <Spinner class="text-primary" />正在加载…
      </span>
    </div>
    <div v-if="paginate" class="app-report-pagination flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-muted-foreground">
      <span aria-live="polite" aria-atomic="true" class="tabular-nums">{{ visibleRange }}共 {{ total }} 条</span><AppPagination :page="page" :total="total" :page-size="pageSize" :disabled="loading" @page="emit('page', $event)" />
    </div>
  </div>
</template>

<style scoped>
.app-report-table :deep([data-slot="table-container"]) { min-height:0; max-height:var(--table-height); scroll-padding-block:var(--table-row-height); border-radius:var(--radius-md); border:1px solid var(--border); }
.app-report-table :deep(table) { min-width:var(--table-width); border-collapse:separate; border-spacing:0; }
.app-report-table :deep(:is(th,td)) { height:var(--table-row-height); padding:var(--table-cell-padding); white-space:nowrap; border-bottom:1px solid var(--surface-edge); }
.app-report-table :deep(td[colspan]) { height:80px; white-space:normal; }
.app-report-table :deep(th),.app-report-table :deep(tfoot td) { position:sticky; top:0; z-index:2; background:var(--card); }
.app-report-table :deep(th) { color:var(--report-table-head-ink); background:var(--muted); font-size:var(--table-heading); font-weight:var(--table-heading-weight,500); line-height:var(--table-heading-line,18px); }
.app-report-table :deep(tfoot td) { top:auto; bottom:0; background:var(--muted); font-weight:500; }
.app-report-table :deep(tbody tr) { background:var(--card); transition:background-color var(--motion-control); }
.app-report-table :deep(tbody tr:is(:hover,:focus-within)) { background:color-mix(in srgb,var(--primary) 5%,var(--card)); }
.app-report-table :deep(tbody tr.selected td:first-child) { box-shadow:inset 3px 0 var(--primary); }
.app-report-table :deep(tfoot td) { border-top:1px solid var(--input); border-bottom:0; font-variant-numeric:tabular-nums; }
.app-report-table :deep([data-fixed="left"]) { border-inline-end:1px solid var(--border); }
.app-report-table :deep([data-fixed="right"]) { border-inline-start:1px solid var(--border); }
.app-report-table :deep(thead:hover [role="separator"]:not(:hover,:focus-visible)) { background:linear-gradient(var(--input),var(--input)) center/1px 60% no-repeat; }
.app-report-table :deep(tbody tr:is(.selected,[aria-selected=true],:focus-visible)) {
  background:color-mix(in srgb,var(--ring) 13%,var(--card));
}
.app-report-table :deep(tbody tr:focus-visible) { outline:2px solid var(--ring); outline-offset:-2px; }
.app-report-table :deep(tr.invalid) { background:color-mix(in srgb,var(--destructive) 8%,var(--card)); }
.app-report-table :deep(tbody td[data-fixed]) { position:sticky; z-index:1; background:inherit; }
.app-report-table :deep(th[data-fixed]),.app-report-table :deep(tfoot td[data-fixed]) { z-index:3; }
.app-report-table :deep([data-fixed="left"]) { left:0; }
.app-report-table :deep([data-fixed="right"]) { right:0; }
.app-report-table-cell { display:inline-block; flex-shrink:0; max-width:100%; vertical-align:middle; overflow:hidden; text-overflow:ellipsis; }
.app-report-table-cell--controls { display:inline-flex; align-items:center; gap:var(--space-2); overflow:visible; max-width:none; }
@media(max-width:600px) { .app-report-table :deep(tbody td[data-fixed]) { position:static; } }
@container data-table (min-width: 1520px) {
  .app-report-table :deep(:is(th,td)) { height:max(var(--table-row-height), var(--report-row-height)); padding-inline:var(--table-gutter); }
}
</style>
