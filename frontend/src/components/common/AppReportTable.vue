<script setup lang="ts" generic="T extends object">
import { FlexRender } from '@tanstack/vue-table'
import { useReportTable } from '@/composables/useReportTable'
import type { WidthMap } from '@/utils/resolveTableWidths'
import { Button } from '@/components/ui/button'
import { Empty } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import type { PropType, VNode } from 'vue'
import type { ReportColumn, ReportRowProps } from '@/types/reportTable'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import AppPagination from './AppPagination.vue'
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useMutationObserver, useResizeObserver } from '@vueuse/core'

const props = defineProps({
  tableId: { type: String, required: true },
  viewId: { type: String, default: 'all' },
  columnVisibility: { type: Object as PropType<Record<string, boolean>>, default: () => ({}) },
  items: { type: Array as PropType<T[]>, default: () => [] },
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 10 },
  loading: Boolean,
  paginate: { type: Boolean, default: true },
  columns: { type: Array as PropType<readonly ReportColumn<T>[]>, required: true },
  rowKey: { type: Function as PropType<(row: T) => string | number>, required: true },
  rowClassName: { type: Function as PropType<(row: T, index: number) => string> },
  rowProps: { type: Function as PropType<ReportRowProps<T>> },
  summary: Boolean,
  flexHeight: Boolean,
  maxHeight: { type: Number as PropType<number | null>, default: 540 },
  stretchBeyondCaps: { type: Boolean, default: true },
})
const emit = defineEmits<{ page: [page: number] }>()
const slots = defineSlots<{
  [name in `c${number}`]?: (props: { row: T; index: number }) => VNode[]
} & {
  [name in `header-c${number}` | `summary-c${number}`]?: () => VNode[]
} & {
  empty?: () => VNode[]
  toolbar?: (props: { resetWidths: () => void }) => VNode[]
  footer?: () => VNode[]
}>()
const root = ref<HTMLElement>()
const visibleRange = computed(() => {
  const offset = (props.page - 1) * props.pageSize
  if (!props.items.length || props.total <= props.pageSize || offset >= props.total) return ''
  const last = Math.min(offset + props.items.length, props.total)
  return last === offset + 1 ? `第 ${last} 条 · ` : `${offset + 1}–${last} 条 · `
})
const scroller = computed(() => root.value?.querySelector<HTMLElement>('[data-slot="table-container"]'))
watch(() => props.page, () => {
  if (scroller.value) scroller.value.scrollTop = 0
}, { flush: 'post' })

const controlWidths = shallowRef<WidthMap>({})
const containerWidth = ref(0)
const contentWidths = shallowRef<WidthMap>({})
const { columns, rows, width: tableWidth, setWidth, resetWidths } = useReportTable<T>(
  props, containerWidth, controlWidths, contentWidths,
)

function measureColumns() {
  if (!root.value || props.loading) return
  if (scroller.value?.clientWidth) containerWidth.value = scroller.value.clientWidth
  // 分页时复用每列首次有数据时的正文宽度。表头和操作控件始终按实际尺寸保护。
  const paged = props.total > props.pageSize
  const measured: HTMLElement[] = []
  for (const content of root.value.querySelectorAll<HTMLElement>('[data-fit-column]')) {
    const interactive = content.querySelector('button, a[href], input, select, textarea, [role="checkbox"], [role="combobox"]')
    const controls = !!interactive && !interactive.closest('[data-truncate]')
    content.classList.toggle('app-report-table-cell--controls', controls)
    const title = interactive ? '' : content.textContent.trim()
    if (content.title !== title) content.title = title
    if (controls || content.parentElement?.tagName === 'TH' || !paged || contentWidths.value[content.dataset.fitColumn!] == null) {
      measured.push(content)
    }
  }
  const minimums: WidthMap = {}
  const preferred: WidthMap = paged ? { ...contentWidths.value } : {}
  for (const content of measured) {
    const cell = content.parentElement!
    const style = getComputedStyle(cell)
    const key = content.dataset.fitColumn!
    const required = cell.tagName === 'TH' || content.classList.contains('app-report-table-cell--controls')
    if (!required && (!props.items.length || !containerWidth.value)) continue
    const widths = required ? minimums : preferred
    const text = content.querySelector<HTMLElement>('[data-truncate]')
    const width = Math.ceil(Math.max(content.scrollWidth, text?.scrollWidth ?? 0)
      + (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0) + 2)
    widths[key] = Math.max(widths[key] || 0, width)
  }
  if (JSON.stringify(minimums) !== JSON.stringify(controlWidths.value)) controlWidths.value = minimums
  if (JSON.stringify(preferred) !== JSON.stringify(contentWidths.value)) contentWidths.value = preferred
}
let measureQueued = false
function scheduleMeasureColumns() {
  if (measureQueued) return
  measureQueued = true
  queueMicrotask(() => {
    measureQueued = false
    measureColumns()
  })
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
  measureColumns()
  useResizeObserver(scroller, scheduleMeasureColumns)
  useMutationObserver(root, records => {
    if (records.some(changesCell)) scheduleMeasureColumns()
  }, { childList: true, characterData: true, subtree: true })
})
watch(() => props.loading, scheduleMeasureColumns, { flush: 'post' })

watch(() => props.tableId, () => {
  contentWidths.value = {}
  scheduleMeasureColumns()
}, { flush: 'post' })
onBeforeUnmount(() => { measureQueued = false })

function resizeFromKeyboard(event: KeyboardEvent, column: typeof columns.value[number]) {
  if (props.loading || event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key === 'Home') {
    event.preventDefault()
    column.reset()
    return
  }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  event.stopPropagation()
  const delta = event.key === 'ArrowLeft' ? -16 : 16
  const next = Math.max(column.min, Math.round(column.width) + delta)
  if (next !== column.width) setWidth(column.key, next)
}
</script>

<template>
  <div ref="root" role="group" class="app-report-table relative min-w-0" :class="{ 'flex h-full flex-col': flexHeight }"
    :style="{ '--table-height': flexHeight || !maxHeight ? 'none' : maxHeight + 'px', '--table-width': tableWidth + 'px', '--table-fit-width': props.stretchBeyondCaps ? 'max(100%, var(--table-width))' : 'var(--table-width)' }" :aria-busy="loading">
    <div v-if="slots.toolbar" class="table-controls"><slot name="toolbar" :reset-widths="resetWidths" /></div>
    <Table class="table-fixed leading-5 tabular-nums">
      <TableCaption v-if="$attrs['aria-label']" class="sr-only">{{ $attrs['aria-label'] }}</TableCaption>
      <colgroup><col v-for="col in columns" :key="col.key" :style="{ width: col.width + 'px' }" /></colgroup>
      <TableHeader>
        <TableRow>
          <TableHead v-for="col in columns" :key="col.key" scope="col"
            :aria-sort="col.sort?.direction === 1 ? 'ascending' : col.sort?.direction === -1 ? 'descending' : undefined"
            :class="col.className" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key">
              <Button v-if="col.sort" type="button" variant="ghost" size="sm" class="h-auto px-0" @click="col.sort.toggle()">
                <slot :name="`header-${col.key}` as `header-c${number}`">{{ col.title }}</slot>
                <span aria-hidden="true">{{ col.sort.direction === 1 ? '↑' : col.sort.direction === -1 ? '↓' : '↕' }}</span>
              </Button>
              <slot v-else :name="`header-${col.key}` as `header-c${number}`">{{ col.title }}</slot>
            </span>
            <span v-if="col.title && col.resizable" role="separator" :tabindex="loading ? -1 : 0" aria-orientation="vertical"
              :aria-label="`调整${col.title}列宽`" :aria-valuenow="Math.round(col.width)" :aria-valuemin="col.min"
              :aria-valuemax="Math.max(Math.round(col.width), containerWidth, 360)"
              title="拖动或用左右键调整列宽，双击或按 Home 恢复" @dblclick="!loading && col.reset()"
              class="absolute inset-y-1 right-0 w-1.5 touch-none cursor-col-resize rounded-sm hover:bg-border focus-visible:bg-ring"
              @keydown="resizeFromKeyboard($event, col)"
              @mousedown.left.prevent="!loading && col.resize($event)" @touchstart="!loading && col.resize($event)" />
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="{ row, index, id, cells } in rows" :key="id" :class="rowClassName?.(row, index)" v-bind="rowProps?.(row, index)">
          <TableCell v-for="(col, position) in columns" :key="col.key" :class="col.className" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key">
              <slot :name="col.key as `c${number}`" :row="row" :index="index">
                <FlexRender :cell="cells[position]" />
              </slot>
            </span>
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
          <TableCell v-for="col in columns" :key="col.key" :class="col.className" :data-fixed="col.fixed" :style="{ textAlign: col.align }">
            <span class="app-report-table-cell" :data-fit-column="col.key"><slot :name="`summary-${col.key}` as `summary-c${number}`" /></span>
          </TableCell>
        </TableRow>
      </tfoot>
    </Table>
    <div v-if="loading && items.length" role="status" aria-label="正在加载" class="absolute inset-0 z-10 grid place-items-center bg-background/45">
      <span class="inline-flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm text-muted-foreground shadow-sm">
        <Spinner class="text-primary" aria-hidden="true" />正在加载…
      </span>
    </div>
    <div v-if="slots.footer" class="table-controls"><slot name="footer" /></div>
    <div v-else-if="paginate" class="app-report-pagination table-controls flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-muted-foreground">
      <span aria-live="polite" aria-atomic="true" class="tabular-nums">{{ visibleRange }}共 {{ total }} 条</span><AppPagination :page="page" :total="total" :page-size="pageSize" :disabled="loading" @page="emit('page', $event)" />
    </div>
  </div>
</template>

<style scoped>
.table-controls { width:100%; margin-inline:0; }
.app-report-table :deep([data-slot="table-container"]) { min-height:0; max-height:var(--table-height); scroll-padding-block:var(--table-row-height); border-radius:var(--radius-md); border:1px solid var(--border); }
.app-report-table :deep(table) { width:var(--table-fit-width); margin-inline:auto; border-collapse:separate; border-spacing:0; }
.app-report-table :deep(:is(th,td)) { padding:var(--table-cell-padding); padding-inline:var(--table-gutter); white-space:nowrap; border-bottom:1px solid var(--surface-edge); }
.app-report-table :deep(td) { height:max(var(--table-row-height), var(--report-row-height)); }
.app-report-table :deep(td[colspan]) { height:80px; white-space:normal; }
.app-report-table :deep(th),.app-report-table :deep(tfoot td) { position:sticky; top:0; z-index:2; }
.app-report-table :deep(tbody tr) { background:var(--card); transition:background-color var(--motion-control); }
.app-report-table :deep(tbody tr:is(:hover,:focus-within)) { background:color-mix(in srgb,var(--primary) 5%,var(--card)); }
.app-report-table :deep(tbody tr.selected td:first-child) { box-shadow:inset 3px 0 var(--primary); }
.app-report-table :deep(tfoot td) { top:auto; bottom:0; border-top:1px solid var(--input); border-bottom:0; font-variant-numeric:tabular-nums; }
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
</style>
