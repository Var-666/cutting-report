<script setup lang="ts">
import { Skeleton } from '@/components/ui/skeleton'
import StatusBadge from '@/components/common/StatusBadge.vue'
import type { PropType } from 'vue'
import { computed } from 'vue'
import MetricSparkline from '@/components/common/MetricSparkline.vue'
import AppIcon from '@/components/common/AppIcon.vue'

const props = defineProps({
  title: { type: String, required: true },
  color: { type: String, default: 'rgb(var(--primary-color))' },
  value: { type: [String, Number] as PropType<string | number | null>, default: null },
  precision: { type: Number, default: 0 },
  unit: { type: String, default: '' },
  status: { type: String, default: '' },
  direction: { type: String, default: 'flat' },
  series: { type: Array, default: () => [] },
  loading: Boolean,
  icon: { type: String, default: '' },
  trendLabel: { type: String, default: '近期每日趋势' },
  variant: { type: String as PropType<'home' | 'report'>, default: 'home' },
})
const numericValue = computed(() => typeof props.value === 'number' && Number.isFinite(props.value) ? props.value : null)
const formattedValue = computed(() => numericValue.value === null ? props.value ?? '暂无数据' : numericValue.value.toLocaleString('zh-CN', { minimumFractionDigits: props.precision, maximumFractionDigits: props.precision }))
const visibleUnit = computed(() => !props.loading && props.value !== null ? props.unit : '')
</script>

<template>
  <div class="home-kpi min-w-0 flex flex-col items-stretch justify-between gap-4 p-4" :class="variant === 'report' ? 'home-kpi--report' : 'min-h-[132px]'" :style="{ '--kpi-color': color }" :aria-label="`${title}：${loading ? '正在加载' : [formattedValue, visibleUnit].filter(Boolean).join(' ')}`">
    <div class="flex items-center flex-wrap justify-between gap-2">
      <div class="home-kpi__title flex items-center gap-2"><span v-if="icon" class="home-kpi__icon"><AppIcon :name="icon" :size="18" tone="current" :style="{ color }" /></span><span v-else class="size-2 rounded-full" :style="{ backgroundColor: color }" aria-hidden="true" /><span class="text-muted-foreground text-xs font-medium leading-[18px]">{{ title }}</span></div>
      <StatusBadge v-if="!loading && status" :severity="direction === 'up' ? 'success' : direction === 'down' ? 'error' : 'default'" :aria-label="status">{{ status.replace(' 较上月', '') }}</StatusBadge>
    </div>
    <slot name="value"><div class="flex flex-wrap items-baseline font-semibold tabular-nums" :class="!loading && value === null ? 'text-sm' : 'text-[length:var(--font-home-kpi-value)] leading-[1.2] tracking-tight whitespace-nowrap'">
      <Skeleton style="width:60%;height:36px" v-if="loading" aria-label="正在获取生产数据" role="status" />
      <span v-else class="max-w-full truncate" :title="String(formattedValue)">{{ formattedValue }}</span>
      <span v-if="visibleUnit" class="ml-1 shrink-0 text-xs font-normal tracking-normal text-muted-foreground">{{ visibleUnit }}</span>
    </div></slot>
    <slot name="footer">
      <div v-if="trendLabel || series.length > 1" class="home-kpi__trend flex items-center justify-between gap-2">
        <span v-if="trendLabel" class="text-muted-foreground text-xs">{{ trendLabel }}</span>
        <Skeleton style="width:var(--kpi-sparkline-width);height:var(--home-trend-height)" v-if="loading" />
        <MetricSparkline v-else-if="series.length" class="h-[var(--home-trend-height)] w-[var(--kpi-sparkline-width)] shrink-0" :variant="variant === 'report' ? 'line' : 'bar'" :values="series" :label="`${title}趋势`" />
      </div>
    </slot>
  </div>
</template>

<style scoped>
.home-kpi { --home-trend-height:28px; }
.home-kpi__icon { flex-shrink:0; }
.home-kpi--report { --font-home-kpi-value:var(--font-kpi-value); display:grid; grid-template-columns:minmax(0,1fr); grid-template-rows:minmax(var(--kpi-icon-size),auto) auto; min-height:92px; padding:var(--space-3); gap:var(--space-2); border:var(--panel-border); border-radius:var(--report-panel-radius); background:rgb(var(--container-bg-color)); }
.home-kpi--report .home-kpi__title { min-width:0; color:var(--text-color-2); font-weight:500; }
.home-kpi--report .home-kpi__trend { flex-wrap:wrap; align-content:end; align-items:end; }
.home-kpi--report .home-kpi__trend :deep(.data-sparkline) { width:var(--kpi-trend-width); height:var(--kpi-trend-height); margin-left:auto; opacity:.78; }
</style>
