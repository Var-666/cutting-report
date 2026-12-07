<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { NButton, NRadioButton, NRadioGroup, useThemeVars } from 'naive-ui'
import type { ProfileCuttingBucket } from '../api/generated/types.gen'
import { formatChineseDate } from '../utils/dateDisplay'
import { formatProfileCuttingMetric, profileCuttingChartOption, profileCuttingMetrics as definitions, type ProfileCuttingMetric } from '../utils/profileCuttingChart.ts'
import AppReportTable from './AppReportTable.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import ReportChart from './WeldingChart.vue'

const props = defineProps<{ kind: 'production' | 'processing'; appliedPeriod: string; rows: ProfileCuttingBucket[]; hourly: boolean; busy: boolean }>()
const theme = useThemeVars()
const choices: ProfileCuttingMetric[] = props.kind === 'production' ? ['lot_count', 'part_count'] : ['cut_length_m', 'hole_count']
const selected = shallowRef<ProfileCuttingMetric>(choices[0])
const metric = computed(() => definitions[selected.value])
const title = props.kind === 'production' ? '生产趋势' : '加工量趋势'
const hasChartData = computed(() => props.rows.some(row => row.lot_count > 0 && row[selected.value] !== null))
const option = computed(() => profileCuttingChartOption(props.rows, selected.value, props.hourly ? 'hour' : 'day', theme.value))
const showData = ref(false)
const hasProduction = computed(() => props.rows.some(row => row.lot_count > 0))
const dataVisible = computed(() => showData.value && hasProduction.value)
const hasData = computed(() => dataVisible.value || hasChartData.value)
const page = ref(1)
const pageSize = 10
const pageCount = computed(() => Math.max(1, Math.ceil(props.rows.length / pageSize)))
const pageRows = computed(() => props.rows.slice((page.value - 1) * pageSize, page.value * pageSize))
const columns = computed(() => [
  { key: 'c0', title: props.hourly ? '小时' : '日期', width: 140 },
  { key: 'c1', title: `${metric.value.name}（${metric.value.unit}）`, width: 150, align: 'right' },
] as const)

watch([() => props.appliedPeriod, pageCount], ([period, lastPage], [previousPeriod]) => {
  page.value = period === previousPeriod ? Math.min(page.value, lastPage) : 1
})
</script>

<template>
  <ReportTrendPanel :title="title" :subtitle="hourly ? '按小时 · 北京时间' : '按天 · 北京时间'"
    :chart-label="`${title}，${metric.name}`" :height="245" :show-chart="!dataVisible" :show-table="dataVisible" :loading="busy"
    :has-data="hasData" :empty="!hasData" empty-title="暂无可绘制的数据"
    empty-message="可切换指标或选择其他统计区间。" retry-label="">
    <template #actions>
      <div class="profile-trend-actions">
        <NRadioGroup v-model:value="selected" :aria-label="`${title}指标`" size="small">
          <NRadioButton v-for="choice in choices" :key="choice" :value="choice">{{ definitions[choice].name }}</NRadioButton>
        </NRadioGroup>
        <NButton v-if="hasProduction" size="small" :type="dataVisible ? 'primary' : 'default'" :secondary="dataVisible"
          :aria-label="`${title}数据表`" :aria-pressed="dataVisible"
          @click="showData = !showData">数据表</NButton>
      </div>
    </template>
    <template #chart><ReportChart v-if="hasChartData" :option="option" :label="metric.name" aria-hidden="true" /></template>
    <template #table>
      <AppReportTable flex-height :items="pageRows" :columns="columns" :row-key="row => row.period"
        :aria-label="`${title}，${metric.name}数据表`"
        :page="page" :page-size="pageSize" :total="rows.length" :paginate="rows.length > pageSize" @page="page = $event">
        <template #c0="{ row }">{{ hourly ? row.period.slice(11, 16) : formatChineseDate(row.period) }}</template>
        <template #c1="{ row }">{{ formatProfileCuttingMetric(row[selected]) }}</template>
      </AppReportTable>
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0;min-width:0}
.profile-trend-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
:deep(.report-trend-panel__chart){border:0;background:transparent}
</style>
