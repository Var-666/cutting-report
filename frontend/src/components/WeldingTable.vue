<script setup lang="ts">
import type { PropType } from 'vue'
import type { DataTableBaseColumn } from 'naive-ui'
import type { DataRow } from '../types/api'
import type { WeldingJobRow, WeldingPartRow, WeldingRow } from '../types/welding'
import { computed, h } from 'vue'
import { NButton, NTag } from 'naive-ui'
import AppReportTable from './AppReportTable.vue'
import { weldingColumns, weldingVisibleColumns, weldingColumnLayout, weldingDisplay, weldingJobStationDisplay, weldingWaitingTimeSource } from '../utils/weldingReport.ts'

const props = defineProps({
  kind: { type: String, required: true },
  items: { type: Array as PropType<WeldingRow[]>, default: () => [] },
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 10 },
  loading: Boolean,
  production: Boolean,
  paginate: { type: Boolean, default: true },
})
const emit = defineEmits<{ page: [page: number]; detail: [row: WeldingJobRow | WeldingPartRow]; copy: [value: string] }>()
const columns = computed(() => {
  const columns = weldingColumns[props.kind]
  const fields = props.kind === 'seams'
    ? columns : weldingVisibleColumns[props.production ? 'production' : props.kind].flatMap(key => columns.filter(([column]) => column === key))
  const values: DataTableBaseColumn<WeldingRow>[] = fields.map(([key, title], index): DataTableBaseColumn<WeldingRow> => ({ key, title, ...weldingColumnLayout[key], fixed: index === 0 ? 'left' : undefined, titleAlign: weldingColumnLayout[key].align, ellipsis: { tooltip: true },
    render: row => {
      const value = (row as unknown as DataRow)[key]
      if ('project_status' in row && !value) {
        if (key === 'project_no') return row.project_status === 'ambiguous' ? '归属待核实' : '未归属项目'
        if (key === 'project_name') return '—'
      }
      if (props.production && key === 'end_time' && 'weld_type_label' in row) {
        const label = weldingDisplay(value, key)
        return h(NButton, { text: true, title: '查看作业详情', 'aria-label': `查看作业详情：${label}`, onClick: () => emit('detail', row) }, { default: () => label })
      }
      if (props.production && value == null && key === 'waiting_time') {
        return h('span', { title: weldingWaitingTimeSource }, '待核实')
      }
      if ('weld_type_label' in row && (key === 'device_no' || key === 'robot_no')) {
        return weldingJobStationDisplay(row, key)
      }
      if (key === 'serial_number') return h(NButton, { text: true, title: `复制：${value || ''}`, disabled: !value, onClick: () => emit('copy', String(value || '')) }, { default: () => weldingDisplay(value, key) })
      if (key === 'state_label' && 'quality_reasons' in row) return h('div', { class: 'welding-state' }, [
        h(NTag, { size: 'small', bordered: false }, { default: () => weldingDisplay(value, key) }),
        row.quality_reasons.length ? props.kind === 'seams'
          ? h(NTag, { size: 'small', type: 'warning', title: row.quality_reasons.join('；') }, { default: () => '异常候选' })
          : h(NButton, { text: true, type: 'warning', size: 'tiny', title: row.quality_reasons.join('；'), onClick: () => emit('detail', row as WeldingJobRow | WeldingPartRow) }, { default: () => '异常候选' }) : null,
      ])
      return weldingDisplay(value, key)
    },
  }))
  if (!props.production && (props.kind === 'parts' || props.kind === 'jobs')) values.push({ key: 'actions', title: '详情', width: 120, fixed: 'right', align: 'center', titleAlign: 'center', render: row => 'weld_type_label' in row || 'project_no' in row ? h(NButton, { size: 'small', onClick: () => emit('detail', row as unknown as WeldingJobRow | WeldingPartRow) }, { default: () => props.kind === 'parts' ? '工件与焊缝' : '作业详情' }) : null })
  return values
})
const rowKey = (row: WeldingRow) => {
  if ('id' in row) return row.id
  if ('project_status' in row) return JSON.stringify([row.production_date, row.project_status, row.project_no])
  return 'production_date' in row ? row.production_date : `${row.device_no}:${row.robot_no}`
}
</script>

<template>
  <AppReportTable class="welding-table-wrap" :columns="columns" :items="items" :row-key="rowKey" :total="total" :page="page" :page-size="pageSize" :loading="loading" :paginate="paginate" :max-height="paginate ? null : undefined" @page="emit('page', $event)" />
</template>

<style scoped>.welding-table-wrap :deep(.welding-state){display:flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap}</style>
