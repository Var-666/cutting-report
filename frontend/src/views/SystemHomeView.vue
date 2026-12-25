<script setup lang="ts">
import RefreshButton from '@/components/common/RefreshButton.vue'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { AcceptableValue } from 'reka-ui'
import { ArrowUpRight, Plus } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Skeleton } from '@/components/ui/skeleton'
import AppIcon from '@/components/common/AppIcon.vue'
import HomeCuttingOverview from '@/components/home/HomeCuttingOverview.vue'
import { markingSource } from '@/api/marking'
import { useReportSeries } from '@/composables/useReportSeries'
import ProductionOverviewCard from '@/components/home/ProductionOverviewCard.vue'
import ProjectIssueChecklist from '@/components/home/ProjectIssueChecklist.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { deviceSelection, loadDevices } from '../state/devices.ts'
import { can, session } from '../state/session'
import { firstPage } from '../state/access'
import { overviewTrendSlots } from '@/api/productionOverview'
import { useProductionOverview } from '../composables/useProductionOverview.ts'
import { useDeviceSelection } from '../composables/useDeviceSelection.ts'
import { canReadLine, productionGroups, productionLineIcon } from '../utils/productionLines.ts'
import { formatChineseMonth } from '../utils/dateDisplay.ts'

const { month, rows, refresh, refreshingAll } = useProductionOverview(() => deviceSelection.items)
const { enterLine, switching } = useDeviceSelection()
const route = useRoute()
const router = useRouter()

watch(() => route.query.report_line_unavailable, async unavailable => {
  if (unavailable !== '1') return
  const failure = await router.replace({
    query: { ...route.query, report_line_unavailable: undefined }, hash: route.hash,
  })
  if (!failure) toast.warning('链接中的产线不可用，请从生产总览重新选择。', {
    id: 'report-line-unavailable', duration: 4000, closeButton: true,
  })
}, { immediate: true })

const showMarking = computed(() => can('marking-report'))
const marking = useReportSeries(() => markingSource('overview', month.value), () => 0, () => showMarking.value)
const markingRow = computed(() => {
  const report = marking.data.value
  const state = report?.meta.report_data
  return {
    line: { type: 'marking' as const, name: '拼板流水线', enabled: report !== null },
    loading: marking.loading.value, preparing: false, error: marking.error.value,
    data: report && state ? {
      metrics: [
        { title: '任务数', value: report.sheets, unit: '张', precision: 0 },
        { title: '月累计划线长度', value: report.length, unit: '米', precision: 2 },
        { title: '任务时间', value: report.seconds == null ? null : report.seconds / 3600, unit: '小时', precision: 2 },
      ],
      dailyTrend: report.periods.map(day => ({ date: day.period, value: day.length })),
      dataAsOf: state.data_as_of, timezone: 'Asia/Shanghai',
      stale: state.stale, refreshing: state.refreshing, refreshFailed: state.refresh_failed,
      empty: report.sheets === null, preparing: false,
    } : null,
  }
})
async function refreshHome() {
  refresh()
  if (showMarking.value) await marking.retry()
}
const groups = computed(() => {
  const types = productionGroups(rows.value.map(row => row.line))
    .map(group => ({ id: group.id, name: group.name, count: group.items.length }))
  if (showMarking.value) types.push({ id: 'marking', name: '拼板流水线', count: 1 })
  return types
})
const lineCount = computed(() => rows.value.length + Number(showMarking.value))
const groupFilter = ref('all')
const activeGroup = computed(() => groups.value.some(group => group.id === groupFilter.value) ? groupFilter.value : 'all')
function selectGroup(value: AcceptableValue | AcceptableValue[]) {
  // Keep the current filter selected when the active ToggleGroup item is activated again.
  if (typeof value === 'string' && value) groupFilter.value = value
}
const markingVisible = computed(() => showMarking.value && ['all', 'marking'].includes(activeGroup.value))
const canRefresh = computed(() => (showMarking.value && !marking.loading.value) || rows.value.some(row => canReadLine(row.line) && !row.loading))

const isAdmin = computed(() => session.user?.role === 'admin')
function canEnterLine(lineType: string) {
  if (!session.user) return false
  if (session.user.role === 'admin') return true
  return Boolean(firstPage(session.user, lineType))
}
const cuttingRows = computed(() => rows.value.filter(row => row.line.type === 'cutting' && row.line.enabled))
const failedLines = computed(() => rows.value.filter(row => row.line.enabled && row.error && (!row.data || row.data.preparing)))
const showBentoRow = computed(() => cuttingRows.value.length > 0 || isAdmin.value)

const filteredRows = computed(() => rows.value.filter(row => activeGroup.value === 'all' || row.line.type === activeGroup.value))
const activeCards = computed(() => activeGroup.value === 'all'
  ? filteredRows.value.filter(row => row.line.enabled)
  : filteredRows.value)
const unconnectedRows = computed(() => activeGroup.value === 'all'
  ? filteredRows.value.filter(row => !row.line.enabled)
  : [])

// Shared 7-day peak scale across cutting lines for honest bar height comparison
const maxCuttingDaily = computed(() => {
  let max = 0
  for (const row of cuttingRows.value) {
    for (const point of overviewTrendSlots(row.data)) {
      if (point.value !== null && point.value > max) max = point.value
    }
  }
  return max
})
</script>

<template>
  <div class="system-home grid min-w-0 grid-cols-1">
    <!-- Minimal Header: no redundant default-line CTA, no giant hero banner -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-baseline gap-3">
        <h1 id="production-overview" tabindex="-1" class="page-heading__title tracking-tight outline-none">生产总览</h1>
        <span class="text-sm tabular-nums text-muted-foreground">{{ formatChineseMonth(month) }}</span>
      </div>
      <RefreshButton label="刷新总览" :loading="refreshingAll || marking.loading.value" :disabled="!canRefresh" @click="refreshHome" />
    </header>

    <!-- Bento Row: Unified Cutting Overview + Live Project Issue Checklist -->
    <section v-if="showBentoRow" class="home-summary grid min-w-0 grid-cols-1 items-stretch gap-4">
      <HomeCuttingOverview
        v-if="cuttingRows.length"
        :rows="cuttingRows"
      />

      <ProjectIssueChecklist
        v-if="isAdmin && session.user"
        :key="session.user.user_id"
        :user-id="session.user.user_id"
        v-slot="{ show, add, remaining, total, pending, loading, saving, error, toggleError, toggle }"
      >
        <Card class="home-issues-card min-w-0 justify-between gap-[var(--surface-gap)]">
          <div class="flex min-w-0 flex-1 flex-col gap-3">
            <div class="flex items-center justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <h2 class="truncate text-sm font-semibold text-foreground">项目问题清单</h2>
                <span v-if="remaining !== null && remaining > 0" class="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs font-medium tabular-nums text-foreground">
                  {{ remaining }} 待处理
                </span>
              </div>
              <Button size="icon-sm" variant="ghost" aria-label="添加问题" title="添加问题" :disabled="saving" @click="add">
                <Plus class="size-4" />
              </Button>
            </div>

            <!-- Surface failed line snapshots directly above the checklist -->
            <div
              v-for="line in failedLines"
              :key="line.line.id"
              class="flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-xs"
              style="background:var(--home-err-soft)"
            >
              <span class="truncate font-medium" style="color:var(--home-err-text)">{{ line.line.name }}读取失败</span>
              <Button size="xs" variant="outline" :aria-label="`重试读取：${line.line.name}`" @click="refresh(line.line.id)">重试</Button>
            </div>

            <p v-if="toggleError" role="alert" class="text-xs text-destructive">完成状态保存失败，{{ toggleError.message }}</p>
            <div v-if="loading" class="space-y-2.5 pt-1" role="status">
              <span class="sr-only">正在读取项目问题清单…</span>
              <Skeleton class="h-8 w-full" aria-hidden="true" />
              <Skeleton class="h-8 w-full" aria-hidden="true" />
              <Skeleton class="h-8 w-4/5" aria-hidden="true" />
            </div>
            <p v-else-if="error" class="flex flex-1 items-center justify-center rounded-xl bg-muted/60 px-3 py-6 text-center text-xs text-muted-foreground">
              清单读取失败，点击右下角打开重试。
            </p>
            <div v-else-if="!pending.length" class="flex flex-1 flex-col items-center justify-center px-3 py-6 text-center text-xs text-muted-foreground">
              <div v-if="total" class="font-medium" style="color:var(--home-ok-text)">待处理已清空</div>
              <div class="mt-0.5">{{ total ? `全部 ${total} 项问题已完成` : '暂无待处理问题' }}</div>
            </div>
            <ul v-else class="divide-y divide-border/70 text-xs">
              <li v-for="issue in pending.slice(0, 4)" :key="issue.issue_id" class="flex items-start gap-2.5 py-2.5 first:pt-1">
                <Checkbox
                  class="mt-0.5 shrink-0"
                  :model-value="false"
                  :disabled="saving"
                  :aria-label="`完成：${issue.title}`"
                  @update:model-value="toggle(issue)"
                />
                <span class="min-w-0 flex-1 text-[13px] font-medium leading-5 text-foreground wrap-anywhere">{{ issue.title }}</span>
                <span class="max-w-[35%] shrink-0 truncate text-xs leading-5 text-muted-foreground" :title="`创建人：${issue.author_name}`">
                  <span class="sr-only">创建人：</span>{{ issue.author_name }}
                </span>
              </li>
            </ul>
          </div>

          <footer class="flex items-center justify-between gap-2 border-t border-border/70 px-0 pb-0 pt-3 text-xs">
            <span v-if="total !== 0" class="tabular-nums text-muted-foreground">
              {{ total !== null && remaining !== null ? `已完成 ${total - remaining} / ${total}` : '管理员共享' }}
            </span>
            <Button variant="link" size="sm"
              type="button"
              data-slot="shortcut"
              class="h-auto p-0 text-inherit ml-auto gap-1"
              aria-haspopup="dialog"
              @click="show"
            >
              <span>管理全部</span>
              <span v-if="remaining" class="sr-only"> {{ remaining }} 待处理</span>
              <ArrowUpRight class="size-3.5" />
            </Button>
          </footer>
        </Card>
      </ProjectIssueChecklist>
    </section>

    <!-- Filter Row & Production Line Cards -->
    <section class="grid min-w-0 grid-cols-1 gap-4" aria-label="产线总览">
      <ToggleGroup v-if="groups.length > 1" type="single" :model-value="activeGroup" size="sm" :spacing="0.5" class="overview-filter max-w-full justify-self-start inline-flex flex-wrap items-center gap-0.5 rounded-lg bg-muted p-1" aria-label="按产线类型查看" @update:model-value="selectGroup">
        <ToggleGroupItem value="all">
          全部 <span class="ml-1 tabular-nums opacity-60">{{ lineCount }}</span>
        </ToggleGroupItem>
        <ToggleGroupItem v-for="group in groups" :key="group.id" :value="group.id">
          {{ group.name }} <span class="ml-1 tabular-nums opacity-60">{{ group.count }}</span>
        </ToggleGroupItem>
      </ToggleGroup>

      <ReportPanelState
        v-if="deviceSelection.error"
        type="error"
        title="产线目录读取失败"
        :message="rows.length ? '仍可使用上次读取的产线目录。' : '暂时无法获取产线，请重试。'"
        action-label="重试"
        @action="loadDevices({ force: true, includeLines: true })"
      />
      <ReportPanelState v-else-if="deviceSelection.loading || !deviceSelection.ready" type="loading" title="正在读取产线目录…" />
      <ReportPanelState v-else-if="!lineCount" title="暂无产线" />

      <div v-if="activeCards.length || markingVisible" class="home-lines grid min-w-0 grid-cols-1 items-stretch gap-4">
        <ProductionOverviewCard
          v-for="row in activeCards"
          :key="row.line.id"
          :row="row"
          :switching="switching"
          :max-daily="maxCuttingDaily"
          :show-demo-badge="!cuttingRows.length"
          :can-enter="canEnterLine(row.line.type)"
          @enter="enterLine(row.line.id)"
          @retry="refresh(row.line.id)"
        />
        <ProductionOverviewCard
          v-if="markingVisible"
          :row="markingRow"
          @retry="marking.retry()"
          :switching="switching"
          @enter="router.push({ name: 'marking-report' })"
        />
      </div>

      <!-- Compact dock for unconnected/disabled lines in "All" view -->
      <div
        v-for="row in unconnectedRows"
        :key="row.line.id"
        class="home-unconnected flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card px-4 py-2.5 text-xs"
        role="article"
        :aria-label="row.line.name"
      >
        <div class="flex items-center gap-2.5">
          <span :data-line-type="row.line.type" class="flex size-7 shrink-0 items-center justify-center rounded-lg bg-(--line-soft) text-(--line-text)">
            <AppIcon :name="productionLineIcon(row.line.type)" :size="15" tone="current" />
          </span>
          <span class="font-medium text-foreground">{{ row.line.name }}</span>
          <span class="text-muted-foreground" role="status">产线未启用</span>
        </div>
        <div class="flex items-center gap-2">
          <Button v-if="canEnterLine(row.line.type)" size="xs" variant="outline" :disabled="switching" :aria-label="`进入产线：${row.line.name}`" @click="enterLine(row.line.id)">进入报表</Button>
          <Button v-if="isAdmin" size="xs" variant="ghost" @click="router.push({ name: 'settings' })">配置数据源</Button>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.system-home {
  --summary-inset: clamp(16px, 1.7cqi, 28px);
  gap: clamp(16px, 1.35cqi, 24px);
}
@container admin-main (min-width: 560px) {
  .home-lines { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container admin-main (min-width: 864px) {
  .home-summary:has(.home-cutting-overview):has(.home-issues-card) {
    grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr);
  }
  .home-lines { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container admin-main (min-width: 1160px) {
  .home-lines:has(> :nth-child(4):last-child),
  .home-lines:has(> :nth-child(7)) { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@container admin-main (min-width: 1800px) {
  .home-lines:has(> :nth-child(6):last-child) { grid-template-columns: repeat(6, minmax(0, 1fr)); }
}
.home-issues-card,
.home-unconnected {
  box-shadow: var(--surface-shadow);
}
.home-issues-card {
  padding: var(--summary-inset);
}
.home-unconnected {
  border-color: var(--surface-edge);
}
@container admin-main (min-width: 1520px) {
  .home-issues-card li {
    padding-block: 12px;
  }
  .home-issues-card li span {
    font-size: 13.5px;
    line-height: 1.5;
  }
}
.overview-filter {
  background: var(--surface-inset);
}
.overview-filter :deep([data-slot="button"]) {
  height: 28px;
  padding-inline: 10px;
  font-size: 12px;
  color: var(--muted-foreground);
}
.overview-filter :deep([data-slot="toggle-group-item"][data-state="on"]) {
  background: light-dark(var(--card), rgb(255 255 255 / .11));
  color: var(--foreground);
  font-weight: 500;
  box-shadow: var(--surface-selected-shadow);
}
</style>
