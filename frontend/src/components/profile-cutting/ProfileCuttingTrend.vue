<script setup lang="ts">
import { useChartPalette } from '@/theme/reportVariables'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { computed, shallowRef } from 'vue'
import type { ProfileCuttingBucket } from '@/api/generated/types.gen'
import { metricValue, profileCuttingChartOption, profileCuttingMetrics as definitions, type ProfileCuttingMetric } from '@/utils/profileCuttingChart.ts'
import AppSelect from '@/components/common/AppSelect.vue'
import ReportTrendPanel from '@/components/reports/ReportTrendPanel.vue'
import ReportChart from '@/components/reports/AsyncReportChart'

const props = defineProps<{ kind: 'production' | 'processing'; rows: ProfileCuttingBucket[]; hourly: boolean; busy: boolean }>()
const theme = useChartPalette()
const choices: ProfileCuttingMetric[] = props.kind === 'production' ? ['completed_parts', 'lot_count', 'part_length_m', 'part_count', 'cut_length_m', 'hole_count'] : ['running', 'idle', 'utilization']
const selected = shallowRef<ProfileCuttingMetric>(choices[0])
const metric = computed(() => definitions[selected.value])
const title = props.kind === 'production' ? '生产趋势' : '设备运行趋势'
const hasChartData = computed(() => props.rows.some(row => metricValue(row, selected.value) !== null && (props.kind === 'processing' || row.lot_count > 0 || row.activity.completed_parts > 0)))
const option = computed(() => profileCuttingChartOption(props.rows, selected.value, props.hourly ? 'hour' : 'day', theme.value))
</script>

<template>
  <ReportTrendPanel :title="title" :subtitle="hourly ? '按小时 · 北京时间' : '按天 · 北京时间'"
    :chart-label="`${title}，${metric.name}`" :show-table="false" :loading="busy"
    :has-data="hasChartData" :empty="!hasChartData" empty-title="暂无可绘制的数据"
    empty-message="可切换指标或选择其他统计区间。" retry-label="">
    <template #actions>
      <AppSelect v-if="kind === 'production'" v-model="selected" class="metric-choice" size="small" aria-label="生产趋势指标">
        <option v-for="choice in choices" :key="choice" :value="choice">{{ definitions[choice].name }}</option>
      </AppSelect>
      <Tabs v-else v-model="selected" :aria-label="`${title}指标`"><TabsList>
        <TabsTrigger v-for="choice in choices" :key="choice" :value="choice">{{ definitions[choice].name }}</TabsTrigger>
      </TabsList></Tabs>
    </template>
    <template #chart><ReportChart v-if="hasChartData" :option="option" :label="metric.name" aria-hidden="true" /></template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0;min-width:0}
.metric-choice { width: 10em }
</style>
