<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import type { DataTableBaseColumn } from 'naive-ui'
import { useThemeVars } from 'naive-ui'
import { getProfileCuttingMonthly } from '../api/profileCutting.ts'
import type { ProfileCuttingBucket, ProfileCuttingMonthlyReport } from '../api/generated/types.gen'
import { pollReportUpdates, type ReportReadMode } from '../api/reportRequests.ts'
import { formatChineseMonth } from '../utils/dateDisplay.ts'
import { profileCuttingChartOption } from '../utils/profileCuttingChart.ts'
import { toError } from '../utils/errors.ts'
import AppReportTable from './AppReportTable.vue'
import ReportDataStatus from './ReportDataStatus.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import ReportChart from './WeldingChart.vue'

const props = defineProps<{ lineId: string; today: string; revision: number }>()
const monthly = shallowRef<ProfileCuttingMonthlyReport | null>(null)
const loading = shallowRef(false)
const preparing = shallowRef(false)
const error = shallowRef('')
const refresh = shallowRef(0)
const theme = useThemeVars()
const rows = computed(() => monthly.value?.rows ?? [])
const option = computed(() => profileCuttingChartOption([...rows.value].reverse(), 'cut_length_m', 'month', theme.value))
const updating = computed(() => loading.value || Boolean(monthly.value?.meta.report_data.refreshing && !error.value))

watch([() => props.lineId, () => props.today, () => props.revision, refresh],
  async ([lineId, today, revision, retry], previous, onCleanup) => {
    if (lineId !== previous[0] || today !== previous[1]) monthly.value = null
    const sameScope = lineId === previous[0] && today === previous[1]
    const mode: ReportReadMode = sameScope && (revision !== previous[2] || retry !== previous[3]) ? 'refresh' : 'read'
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    const signal = controller.signal
    loading.value = true
    preparing.value = false
    error.value = ''
    try {
      const result = await getProfileCuttingMonthly(lineId, today, {
        signal, mode, onPreparing: () => { if (!signal.aborted) preparing.value = true },
      })
      if (signal.aborted) return
      monthly.value = result
      loading.value = false
      preparing.value = false
      await pollReportUpdates(result, () => getProfileCuttingMonthly(lineId, today, { signal, mode: 'poll' }),
        value => { monthly.value = value }, signal)
    } catch (cause) {
      if (!signal.aborted) error.value = toError(cause).message
    } finally {
      if (!signal.aborted) loading.value = false
    }
  }, { immediate: true })

const columns: DataTableBaseColumn<ProfileCuttingBucket>[] = [
  { key: 'c0', title: '生产月份', render: row => formatChineseMonth(row.period) },
  { key: 'c1', title: '完工原料（份）', align: 'right', render: row => row.lot_count },
  { key: 'c2', title: '套料零件（件）', align: 'right', render: row => row.part_count ?? '—' },
  { key: 'c3', title: '切割长度（米）', align: 'right', render: row => row.cut_length_m?.toFixed(3) ?? '—' },
  { key: 'c4', title: '开孔数（个）', align: 'right', render: row => row.hole_count ?? '—' },
  { key: 'c5', title: '待核对（份）', align: 'right', render: row => row.review_count },
]
</script>

<template>
  <ReportTrendPanel title="月度型材切割汇总" subtitle="近 12 个月 · 切割长度趋势" chart-label="月度切割长度趋势"
    :summary-table-rows="rows.length || undefined" fit-table-content :has-data="rows.length > 0" :loading="updating" :error="error"
    :loading-title="preparing ? '后台正在准备月度汇总' : '正在读取月度汇总'"
    error-title="月度汇总读取失败" @retry="refresh += 1">
    <template #actions>
      <ReportDataStatus :meta="monthly?.meta" :busy="loading" @refresh="refresh += 1" />
    </template>
    <template #chart>
      <ReportChart v-if="rows.length" :option="option" label="月度切割长度趋势" aria-hidden="true" />
    </template>
    <template #table>
      <AppReportTable :items="rows" :columns="columns" :row-key="row => row.period" :paginate="false" :summary="Boolean(monthly)" :max-height="null">
        <template #summary-c0>汇总</template>
        <template #summary-c1>{{ monthly?.summary.lot_count }}</template>
        <template #summary-c2>{{ monthly?.summary.part_count ?? '—' }}</template>
        <template #summary-c3>{{ monthly?.summary.cut_length_m?.toFixed(3) ?? '—' }}</template>
        <template #summary-c4>{{ monthly?.summary.hole_count ?? '—' }}</template>
        <template #summary-c5>{{ monthly?.summary.review_count }}</template>
      </AppReportTable>
    </template>
    <template #footer>
      <p v-if="error && rows.length" class="monthly-error" role="alert">{{ error }}</p>
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0}
:deep(.report-trend-panel__chart){border:0;background:transparent}
.monthly-error{margin:0;padding:var(--space-2) var(--space-4);color:rgb(var(--warning-color))}
</style>
