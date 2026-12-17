<script setup lang="ts">
import type { DataTableBaseColumn } from 'naive-ui'
import type { WeldingJobRow } from '@/types/welding'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { weldingColumnLayout, weldingDisplay, weldingJobDeviceDisplay } from '@/utils/weldingReport'

withDefaults(defineProps<{ items: WeldingJobRow[]; total: number; page?: number; pageSize?: number; loading?: boolean }>(), {
  page: 1,
  pageSize: 10,
})
const emit = defineEmits<{ page: [page: number] }>()

const fields = [
  ['project_no', '项目号'],
  ['project_name', '项目名称'],
  ['serial_number', '工件流水号'],
  ['start_time', '开始时间'],
  ['end_time', '结束时间'],
  ['weld_length_m', '焊接长度(m)'],
  ['working_hours', '焊接时间(h)'],
  ['device_no', '设备号'],
  ['weld_type_label', '焊接类型'],
] as const

const columns = fields.map(([key, title], index): DataTableBaseColumn<WeldingJobRow> => ({
  key,
  title,
  ...weldingColumnLayout[key],
  fixed: index === 0 ? 'left' : undefined,
  titleAlign: weldingColumnLayout[key].align,
  ellipsis: { tooltip: true },
  render: row => {
    const value = row[key]
    if ('project_status' in row && !value) {
      if (key === 'project_no') return row.project_status === 'ambiguous' ? '归属待核实' : '未归属项目'
      if (key === 'project_name') return '—'
    }
    if (key === 'device_no') return weldingJobDeviceDisplay(row)
    return weldingDisplay(value, key, 2)
  },
}))
</script>

<template>
  <AppReportTable :columns="columns" :items="items" :row-key="row => row.id" :total="total"
    :page="page" :page-size="pageSize" :loading="loading" :max-height="null" @page="emit('page', $event)" />
</template>
