<script setup lang="ts">
import { Card } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import StatusBadge from '@/components/common/StatusBadge.vue'
import type { OverviewRow } from '@/composables/useProductionOverview.ts'
import { computed } from 'vue'
import AppIcon from '@/components/common/AppIcon.vue'
import HomeKpiCard from './HomeKpiCard.vue'
import { Skeleton } from '@/components/ui/skeleton'
import { productionLineIcon } from '@/utils/productionLines.ts'
import { formatChineseDateTime } from '@/utils/dateDisplay.ts'

const props = defineProps<{ row: OverviewRow; switching?: boolean }>()
defineEmits<{ enter: []; retry: [] }>()

const result = computed(() => props.row.data?.preparing ? null : props.row.data)
const pending = computed(() => props.row.line.enabled && !result.value && !props.row.error
  && (props.row.loading || props.row.preparing || props.row.data?.preparing))
const metricIcons = computed(() => ['tasks', 'ruler', props.row.line.type === 'profile_cutting' ? 'grid' : 'clock'])
const status = computed(() => {
  const { row } = props
  if (row.loading) return { text: '正在更新', type: 'info' } as const
  if (result.value?.refreshing && result.value.refreshFailed && !row.error) return { text: '正在重试', type: 'warning' } as const
  if (row.error || result.value?.refreshFailed) return { text: '刷新失败', type: 'warning' } as const
  if (result.value?.refreshing) return { text: '后台更新中', type: 'info' } as const
  if (result.value?.stale) return { text: '历史结果待更新', type: 'warning' } as const
  if (result.value?.empty) return { text: '本月暂无生产记录', type: 'default' } as const
  return null
})
</script>

<template>
  <Card class="overview-card min-w-0 gap-0 py-0" :aria-busy="row.loading || !!pending" role="article" :aria-label="row.line.name">
    <header class="overview-line">
      <span class="overview-line-icon">
        <AppIcon :name="productionLineIcon(row.line.type)" :size="16" tone="current" />
      </span>
      <h4 class="overview-card-title">{{ row.line.name }}</h4>
      <Button size="sm" variant="ghost" class="overview-enter px-1"
        :disabled="switching" :aria-label="`进入产线：${row.line.name}`" @click="$emit('enter')">
        进入产线<AppIcon name="chevron-right" :size="14" tone="current" />
      </Button>
    </header>
    <div class="overview-card-body">
      <div v-if="row.line.enabled && result" class="overview-metrics">
        <HomeKpiCard v-for="(metric, index) in result.metrics" :key="metric.title"
          :class="{ 'overview-output': index === 1 }" :title="metric.title" :value="metric.value"
          :unit="metric.unit" :precision="metric.precision" color="rgb(var(--overview-accent))"
          :icon="metricIcons[index]" trend-label="" />
        <StatusBadge v-if="result.demo" class="overview-demo" severity="warning">演示数据</StatusBadge>
      </div>
      <p v-else-if="!row.line.enabled" class="overview-line-state" role="status">
        <StatusBadge>{{ row.line.type === 'profile_cutting' ? '数据源未连接' : '产线未启用' }}</StatusBadge>
      </p>
      <FeedbackAlert v-else-if="row.error" severity="error" role="alert" title="生产数据读取失败">
        <div class="overview-error"><span>当前无可用结果</span><Button size="sm" variant="outline" :aria-label="`重试读取：${row.line.name}`" @click="$emit('retry')">重试</Button></div>
      </FeedbackAlert>
      <div v-else-if="pending" class="overview-metrics" role="status">
        <span class="sr-only">{{ row.preparing || row.data?.preparing ? '生产数据准备中…' : '正在读取本月生产数据…' }}</span>
        <div v-for="i in 3" :key="i" class="home-kpi flex flex-col" :class="{ 'overview-output': i === 2 }" aria-hidden="true">
          <Skeleton class="h-[18px] w-20" />
          <Skeleton :class="i === 2 ? 'h-10 w-2/5' : 'h-[30px] w-1/2'" />
        </div>
      </div>
      <p v-else class="overview-line-state" role="status">尚未读取生产数据</p>
    </div>
    <footer v-if="row.line.enabled && result" class="overview-details" role="status">
      <span class="overview-as-of">数据截至 {{ formatChineseDateTime(result.dataAsOf, '未知', 'Asia/Shanghai') }}
        <template v-if="result.calculatedAt"> · 统计生成 {{ formatChineseDateTime(result.calculatedAt, '--', 'Asia/Shanghai') }}</template>
      </span>
      <StatusBadge v-if="status" :severity="status.type">{{ status.text }}</StatusBadge>
      <Button size="xs" variant="outline" v-if="!row.loading && (row.error || result.refreshFailed)" :aria-label="`重试读取：${row.line.name}`" @click="$emit('retry')">重试</Button>
    </footer>
    <footer v-else-if="pending" class="overview-details" aria-hidden="true"><Skeleton class="h-5 w-2/3" /></footer>
  </Card>
</template>

<style scoped>
.overview-card { --overview-accent:var(--line-accent, var(--primary-color)); }
.overview-card {
  position:relative; container-type:inline-size;
  transition:box-shadow var(--motion-enter), border-color var(--motion-enter);
}
.overview-card:has(.overview-enter:is(:hover, :focus-visible)) {
  border-color:rgb(var(--overview-accent) / .36);
  box-shadow:var(--surface-raised);
}
.overview-line {
  --overview-icon-size:28px;
  display:grid; grid-template-columns:var(--overview-icon-size) minmax(0,1fr) auto;
  align-items:center; gap:var(--space-2); min-height:52px; padding:var(--space-3) var(--space-4);
}
.overview-line-icon {
  display:grid; place-items:center; width:var(--overview-icon-size); height:var(--overview-icon-size);
  border-radius:var(--radius-md); background:rgb(var(--overview-accent) / .11); color:rgb(var(--overview-accent));
}
.overview-card-title { min-width:0; margin:0; overflow-wrap:anywhere; font-size:var(--font-section-title); font-weight:600; line-height:24px; }
.overview-enter { justify-self:end; color:var(--text-color-2); font-size:var(--font-auxiliary); }
.overview-enter::after { content:""; position:absolute; inset:0; border-radius:var(--report-panel-radius); }
.overview-enter:is(:hover,:focus-visible) { color:rgb(var(--overview-accent)); background:transparent; }
.overview-enter .app-icon { margin-inline-start:var(--space-1); transition:translate 160ms ease; }
@media (prefers-reduced-motion: no-preference) { .overview-enter:is(:hover,:focus-visible) .app-icon { translate:2px 0; } }
.overview-card :deep(button:not(.overview-enter)) { position:relative; }

.overview-card-body { flex:1; display:grid; align-content:start; gap:var(--space-3); min-width:0; padding:0 var(--space-4) var(--space-4); }
.overview-demo { grid-area:1 / 1 / 2 / -1; align-self:start; justify-self:end; margin:var(--space-2); }
.overview-metrics { display:grid; grid-template-columns:minmax(0, .92fr) minmax(0, 1.08fr); gap:var(--space-3) 0; }
.overview-metrics :deep(.home-kpi) { min-height:0; padding:0 var(--space-2); gap:var(--space-1); }
.overview-metrics :deep(.home-kpi:not(.overview-output)) { --font-home-kpi-value:var(--font-kpi-value); justify-content:start; }
.overview-metrics :deep(.home-kpi:nth-child(3)) { padding-inline:var(--space-3) 0; border-inline-start:var(--border-width) solid var(--theme-divider-color); }
.overview-metrics :deep(.overview-output) {
  grid-area:1 / 1 / 2 / -1; padding:var(--space-3);
  border-radius:var(--radius-lg);
  background:linear-gradient(110deg,rgb(var(--overview-accent) / .11),rgb(var(--overview-accent) / .04));
}
.overview-metrics :deep(.home-kpi__title) { gap:var(--space-1); }
.overview-metrics :deep(.home-kpi:not(.overview-output) .home-kpi__icon) { filter:saturate(.45); }
.overview-metrics :deep(.home-kpi__trend) { display:none; }
.overview-line-state { margin:0; padding:0; }
.overview-details { min-height:39px; gap:var(--space-1); padding:var(--space-2) var(--space-4); border-top:var(--border-width) solid var(--surface-edge); }
.overview-details,.overview-error { display:flex; align-items:center; flex-wrap:wrap; }
.overview-as-of { color:var(--text-color-3); font-size:var(--font-auxiliary); font-variant-numeric:tabular-nums; }
.overview-error { justify-content:space-between; gap:var(--space-2); overflow-wrap:anywhere; }
@container (min-width:600px) {
  .overview-metrics { grid-template-columns:repeat(3,minmax(0,1fr)); align-items:center; }
  .overview-metrics :deep(.overview-output), .overview-demo { grid-area:1 / 1; }
  .overview-metrics :deep(.home-kpi:not(.overview-output)) { padding-inline:var(--space-5); }
}
</style>
