<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { NRadioButton, NRadioGroup, useThemeVars } from 'naive-ui'
import type { ProfileCuttingBucket } from '../api/generated/types.gen'
import { profileCuttingChartOption, profileCuttingMetrics as definitions, type ProfileCuttingMetric } from '../utils/profileCuttingChart.ts'
import ReportTrendPanel from './ReportTrendPanel.vue'
import ReportChart from './WeldingChart.vue'

const props = defineProps<{ kind: 'production' | 'processing'; rows: ProfileCuttingBucket[]; hourly: boolean; busy: boolean }>()
const theme = useThemeVars()
const choices: ProfileCuttingMetric[] = props.kind === 'production' ? ['lot_count', 'part_count'] : ['cut_length_m', 'hole_count']
const selected = shallowRef<ProfileCuttingMetric>(choices[0])
const metric = computed(() => definitions[selected.value])
const title = props.kind === 'production' ? '生产趋势' : '加工量趋势'
const hasData = computed(() => props.rows.some(row => row.lot_count > 0 && row[selected.value] !== null))
const option = computed(() => profileCuttingChartOption(props.rows, selected.value, props.hourly ? 'hour' : 'day', theme.value))
</script>

<template>
  <ReportTrendPanel :title="title" :subtitle="hourly ? '按小时 · 北京时间' : '按天 · 北京时间'"
    :chart-label="`${title}，${metric.name}`" :height="245" :show-table="false" :loading="busy"
    :has-data="hasData" :empty="!hasData" empty-title="暂无可绘制的数据"
    empty-message="可切换指标或选择其他统计区间。" retry-label="">
    <template #actions>
      <NRadioGroup v-model:value="selected" :aria-label="`${title}指标`" size="small">
        <NRadioButton v-for="choice in choices" :key="choice" :value="choice">{{ definitions[choice].name }}</NRadioButton>
      </NRadioGroup>
    </template>
    <template #chart><ReportChart v-if="hasData" :option="option" :label="metric.name" aria-hidden="true" /></template>
  </ReportTrendPanel>
</template>

<style scoped>
.report-trend-panel{margin:0;min-width:0}
:deep(.report-trend-panel__chart){border:0;background:transparent}
</style>
