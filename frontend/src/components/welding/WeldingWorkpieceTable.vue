<script setup lang="ts">
import type { DataTableBaseColumn, DataTableCreateRowProps } from 'naive-ui'
import type { WeldingWorkpieceRow } from '@/api/generated/types.gen'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { weldingColumnLayout, weldingDisplay } from '@/utils/weldingReport'

withDefaults(defineProps<{ items: WeldingWorkpieceRow[]; total: number; page?: number; pageSize?: number }>(), { page: 1, pageSize: 10 })
const emit = defineEmits<{ page: [page: number]; open: [row: WeldingWorkpieceRow] }>()

const columns: DataTableBaseColumn<WeldingWorkpieceRow>[] = [
  { key: 'project_no', title: '项目号', ...weldingColumnLayout.project_no,
    render: row => row.project_no ?? (row.project_status === 'ambiguous' ? '归属待核实' : '未归属项目') },
  { key: 'project_name', title: '项目名称', ...weldingColumnLayout.project_name, render: row => row.project_name ?? '—' },
  { key: 'serial_number', title: '工件流水号', ...weldingColumnLayout.serial_number, render: row => row.serial_number },
  { key: 'end_time', title: '最后作业结束时间', ...weldingColumnLayout.end_time, render: row => weldingDisplay(row.end_time, 'end_time') },
  { key: 'weld_length_m', title: '焊接长度(m)', ...weldingColumnLayout.weld_length_m, render: row => weldingDisplay(row.weld_length_m, 'weld_length_m', 2) },
  { key: 'working_hours', title: '焊接时间(h)', ...weldingColumnLayout.working_hours, render: row => weldingDisplay(row.working_hours, 'working_hours', 2) },
  { key: 'job_count', title: '作业数', ...weldingColumnLayout.job_count, render: row => weldingDisplay(row.job_count, 'job_count') },
]

const rowProps: DataTableCreateRowProps<WeldingWorkpieceRow> = row => ({
  class: 'welding-workpiece-row',
  tabindex: 0,
  title: `查看 ${row.serial_number} 的焊接作业`,
  onClick: () => emit('open', row),
  onKeydown: (event: KeyboardEvent) => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    emit('open', row)
  },
})
</script>

<template>
  <AppReportTable :items="items" :columns="columns" :row-key="row => row.serial_number" :row-props="rowProps"
    :total="total" :page="page" :page-size="pageSize" :max-height="null" @page="emit('page', $event)" />
</template>

<style scoped>
:deep(.welding-workpiece-row) { cursor:pointer; }
:deep(.welding-workpiece-row:focus-visible) { outline:var(--focus-ring-width) solid rgb(var(--primary-color)); outline-offset:calc(-1 * var(--focus-ring-offset)); }
</style>
