<script setup lang="ts">
import StatusBadge from '@/components/common/StatusBadge.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import AppPagination from '@/components/common/AppPagination.vue'
import { computed } from 'vue'
import type { WeldingWorkpieceRow } from '@/api/generated/types.gen'
import { weldingDisplay } from '@/utils/weldingReport'

const props = withDefaults(defineProps<{
  items: WeldingWorkpieceRow[]
  total: number
  page?: number
  pageSize?: number
  loading?: boolean
}>(), { page: 1, pageSize: 10 })

const emit = defineEmits<{ page: [page: number]; open: [row: WeldingWorkpieceRow] }>()

const pageStart = computed(() => (props.page - 1) * props.pageSize)

function compactEndTime(value: string) {
  if (!value) return '未记录'
  const clean = value.replace('T', ' ')
  return clean.length >= 16 ? clean.slice(0, 16) : clean
}

function handleKeydown(event: KeyboardEvent, row: WeldingWorkpieceRow) {
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  emit('open', row)
}

const workpieceColumns = [
  { key: 'c0', title: '序号', ...columnWidths.sequence, align: 'right' },
  { key: 'c1', title: '项目号', min: 112, max: 160, grow: 1 },
  { key: 'c2', title: '项目名称', ...columnWidths.name },
  { key: 'c3', title: '工件流水号', ...columnWidths.serial },
  { key: 'c4', title: '最后作业结束', ...columnWidths.shortTime },
  { key: 'c5', title: '焊接长度 (m)', ...columnWidths.length, align: 'right' },
  { key: 'c6', title: '焊接时间 (h)', ...columnWidths.length, align: 'right' },
  { key: 'c7', title: '作业数', ...columnWidths.metric, align: 'right' },
] as const

function workpieceProps(row: WeldingWorkpieceRow) {
  return {
    tabindex: 0,
    class: 'cursor-pointer',
    title: `查看 ${row.serial_number} 的焊接作业`,
    onClick: () => emit('open', row),
    onKeydown: (event: KeyboardEvent) => handleKeydown(event, row),
  }
}
</script>

<template>
  <div class="wd-wp-wrap">
    <AppReportTable table-id="welding-workpieces" aria-label="焊接工件明细表"
      :columns="workpieceColumns" :items="items" :row-key="row => `${row.serial_number}:${row.project_no ?? ''}`"
      :paginate="false" :max-height="null" :page="page" :page-size="pageSize" :total="total"
      :row-props="workpieceProps"
    >
      <template #header-c5><i class="lr-th-dot teal" />焊接长度 (m)</template>
      <template #header-c6><i class="lr-th-dot sky" />焊接时间 (h)</template>
      <template #c0="{ index }">{{ pageStart + index + 1 }}</template>
      <template #c1="{ row }">
        <span v-if="row.project_no" :title="row.project_no">{{ row.project_no }}</span>
        <StatusBadge v-else :severity="row.project_status === 'ambiguous' ? 'warning' : 'default'">{{ row.project_status === 'ambiguous' ? '归属待核实' : '未归属' }}</StatusBadge>
      </template>
      <template #c2="{ row }">
        <span :class="row.project_name ? 'font-medium' : 'wd-muted'" :title="row.project_name || undefined">{{ row.project_name ?? '—' }}</span>
      </template>
      <template #c3="{ row }"><span :title="row.serial_number">{{ row.serial_number }}</span></template>
      <template #c4="{ row }">
        <span class="wd-muted" :title="weldingDisplay(row.end_time, 'end_time')">{{ compactEndTime(row.end_time) }}</span>
      </template>
      <template #c5="{ row }">{{ weldingDisplay(row.weld_length_m, 'weld_length_m', 1) }}</template>
      <template #c6="{ row }">{{ weldingDisplay(row.working_hours, 'working_hours', 2) }}</template>
      <template #c7="{ row }">{{ weldingDisplay(row.job_count, 'job_count') }}</template>
    </AppReportTable>

    <div v-if="total > 0" class="lr-pager">
      <div class="lr-pg-left">
        <span>第 {{ pageStart + 1 }}–{{ Math.min(pageStart + items.length, total) }} 条，共 {{ total }} 条</span>
      </div>
      <AppPagination :page="page" :page-size="pageSize" :total="total" :disabled="loading" @page="emit('page', $event)" />
    </div>
  </div>
</template>

<style scoped>
.wd-wp-wrap {
  --wt-fg-3: var(--surface-fg-3);
  font-variant-numeric: tabular-nums lining-nums;
}

.wd-muted { color: var(--wt-fg-3); }
</style>
