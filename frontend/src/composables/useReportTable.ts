import { computed, shallowRef, watch, type Ref } from 'vue'
import {
  columnResizingFeature, columnSizingFeature, columnVisibilityFeature, functionalUpdate,
  rowPaginationFeature, tableFeatures, useTable, type ColumnDef, type ColumnSizingState,
} from '@tanstack/vue-table'
import type { ReportColumn } from '@/types/reportTable'
import { resolveWidths, type WidthMap } from '@/utils/resolveTableWidths'

const features = tableFeatures({ rowPaginationFeature, columnVisibilityFeature, columnSizingFeature, columnResizingFeature })

export function useReportTable<T extends object>(props: {
  tableId: string
  viewId: string
  columns: readonly ReportColumn<T>[]
  items: T[]
  rowKey: (row: T) => number | string
  page: number
  pageSize: number
  total: number
  columnVisibility: Record<string, boolean>
  stretchBeyondCaps: boolean
}, available: Ref<number>, controls: Ref<WidthMap>, content: Ref<WidthMap>) {
  const widthsByView = shallowRef<Record<string, ColumnSizingState>>({})
  watch(() => props.tableId, () => { widthsByView.value = {} })
  const manual = computed(() => widthsByView.value[props.viewId] ?? {})
  const sizing = computed(() => resolveWidths(
    props.columns.filter(column => props.columnVisibility[column.key] !== false),
    available.value, manual.value, controls.value, content.value, props.stretchBeyondCaps,
  ))
  // Auto widths are defaults. TanStack stores only explicit user adjustments.
  const definitions = computed<ColumnDef<typeof features, T>[]>(() => props.columns.map(column => ({
    id: column.key,
    header: column.title,
    size: sizing.value.widths[column.key] ?? column.min,
    minSize: sizing.value.minWidths[column.key] ?? column.min,
    enableResizing: column.resizable !== false,
    cell: ({ row }) => column.render?.(row.original, row.index),
  })))
  const byKey = computed(() => {
    const columns = new Map(props.columns.map(column => [column.key, column]))
    if (columns.size !== props.columns.length) throw new Error('列键重复')
    return columns
  })
  const table = useTable({
    features,
    get data() { return props.items },
    get columns() { return definitions.value },
    getRowId: (item: T) => String(props.rowKey(item)),
    manualPagination: true,
    autoResetPageIndex: false,
    get rowCount() { return props.total },
    columnResizeMode: 'onChange',
    onColumnSizingChange: updater => {
      widthsByView.value = { ...widthsByView.value, [props.viewId]: functionalUpdate(updater, manual.value) }
    },
    state: {
      get pagination() { return { pageIndex: props.page - 1, pageSize: props.pageSize } },
      get columnVisibility() { return props.columnVisibility },
      get columnSizing() { return manual.value },
    },
  })
  const columns = computed(() => table.getLeafHeaders().map(header => {
    const column = header.column
    return {
      ...byKey.value.get(column.id)!,
      width: column.getSize(),
      min: sizing.value.minWidths[column.id],
      resizable: column.getCanResize(),
      resize: header.getResizeHandler(),
      reset: () => column.resetSize(),
    }
  }))
  const rows = computed(() => table.getRowModel().rows.map(row => ({
    row: row.original, index: row.index, id: row.id, cells: row.getVisibleCells(),
  })))
  function setWidth(key: string, width: number) {
    table.setColumnSizing(current => ({ ...current, [key]: width }))
  }
  return { columns, rows, width: computed(() => table.getTotalSize()), setWidth, resetWidths: () => table.resetColumnSizing() }
}
