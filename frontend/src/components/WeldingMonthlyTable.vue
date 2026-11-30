<script setup lang="ts">
import type { DataTableBaseColumn } from 'naive-ui'
import type { WeldingMonthlyRow } from '../types/welding'
import { h } from 'vue'
import AppReportTable from './AppReportTable.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import { formatChineseMonth } from '../utils/dateDisplay'
import { weldingColumnLayout, weldingDisplay, weldingTimeSources } from '../utils/weldingReport'

defineProps<{ rows: WeldingMonthlyRow[]; loading: boolean }>()

const metrics = [
  ['weld_length_m', '焊接长度(m)'],
  ['welding_time', '焊接时间(h)'],
  ['involved_part_count', '焊接件数'],
  ['waiting_time', '等待时长(h)'],
  ['working_hours', '作业用时(h)'],
  ['job_count', '作业数'],
] as const

const columns: DataTableBaseColumn<WeldingMonthlyRow>[] = [
  { key: 'production_month', title: '生产月份', width: 120, render: row => formatChineseMonth(row.production_month) },
  ...metrics.map(([key, title]): DataTableBaseColumn<WeldingMonthlyRow> => ({
    key, title, ...weldingColumnLayout[key],
    render: row => {
      const value = weldingDisplay(row[key], key)
      if (key === 'involved_part_count') return h('span', { title: '按当月统计区间内的有效工件流水号去重' }, value)
      if (key === 'welding_time' || key === 'waiting_time') return h('span', { title: weldingTimeSources[key] }, value)
      return value
    },
  })),
]
</script>

<template>
  <ReportTrendPanel title="月度焊接汇总" :show-chart="false" :height="0" :loading="loading" has-data fit-table-content>
    <template #table>
      <AppReportTable :columns="columns" :items="rows" :row-key="row => row.production_month" :paginate="false" />
    </template>
  </ReportTrendPanel>
</template>
