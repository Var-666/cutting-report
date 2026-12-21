<script setup lang="ts">
import { Card } from '@/components/ui/card'
import shipyard from '@/assets/shipyard.webp'
import { Button } from '@/components/ui/button'
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { deviceSelection, loadDevices } from '../state/devices.ts'
import { useProductionOverview } from '../composables/useProductionOverview.ts'
import { useDeviceSelection } from '../composables/useDeviceSelection.ts'
import { productionGroups, productionLineIcon } from '../utils/productionLines.ts'
import { formatChineseMonth } from '../utils/dateDisplay.ts'
import AppIcon from '@/components/common/AppIcon.vue'
import { session } from '../state/session'
import ProjectIssueChecklist from '@/components/home/ProjectIssueChecklist.vue'
import ProductionOverviewCard from '@/components/home/ProductionOverviewCard.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'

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

const groups = computed(() => productionGroups(rows.value.map(row => row.line))
  .map(group => ({ ...group, rows: rows.value.filter(row => row.line.type === group.id) })))
const currentLine = computed(() => deviceSelection.items.find(line => line.id === deviceSelection.id && line.enabled))
const groupFilter = ref('all')
const activeGroup = computed(() => groups.value.some(group => group.id === groupFilter.value) ? groupFilter.value : 'all')
const visibleGroups = computed(() => groups.value.filter(group => activeGroup.value === 'all' || group.id === activeGroup.value))
const canRefresh = computed(() => rows.value.some(row => row.line.enabled && !row.loading))
const overviewHeading = ref<HTMLElement | null>(null)
const shortcuts = [
  { route: 'pdm-statistics', icon: 'report', label: 'CSS资料统计' },
  { route: 'settings', icon: 'settings', label: '系统设置' },
]

function focusOverview() {
  overviewHeading.value?.focus({ preventScroll: true })
  overviewHeading.value?.scrollIntoView({ block: 'start' })
}
</script>

<template>
  <div class="system-home">
    <div class="portal-top">
      <Card class="portal-hero @container min-w-0 flex-row items-center justify-between px-6 py-4">
        <div class="max-w-full shrink-0">
          <h1 class="font-semibold">生产管理门户</h1>
          <div class="portal-actions">
            <Button v-if="currentLine" size="sm" class="portal-enter" :loading="switching" :disabled="switching"
              @click="enterLine(currentLine.id)">
              <span class="portal-enter-label" :title="currentLine.name">进入 {{ currentLine.name }}</span>
              <AppIcon name="chevron-right" :size="14" tone="current" />
            </Button>
            <Button variant="outline" size="sm" as="a" href="#production-overview" @click.prevent="focusOverview">
              查看生产总览<AppIcon name="arrow-down" :size="14" tone="current" />
            </Button>
          </div>
        </div>
        <img :src="shipyard" alt="" width="1000" height="400"
          fetchpriority="high" class="hidden min-w-0 w-1/2 max-w-[22rem] object-contain @min-[32rem]:block" />
      </Card>
      <Card class="justify-center gap-1 p-4" role="navigation" aria-label="公共功能">
        <h2 class="pl-2 font-semibold">公共功能</h2>
        <RouterLink v-for="item in shortcuts" :key="item.route" :to="{ name: item.route }" class="portal-shortcut">
          <span class="shortcut-icon"><AppIcon :name="item.icon" :size="16" tone="current" /></span>
          <strong class="shortcut-label">{{ item.label }}</strong>
          <AppIcon name="chevron-right" :size="14" tone="current" class="shortcut-arrow" />
        </RouterLink>
        <ProjectIssueChecklist v-if="session.user?.role === 'admin'" :key="session.user.user_id" :user-id="session.user.user_id"
          v-slot="{ show, remaining, open }">
          <button type="button" class="portal-shortcut text-left" aria-haspopup="dialog" :aria-expanded="open" @click="show">
            <span class="shortcut-icon"><AppIcon name="tasks" :size="16" tone="current" /></span>
            <strong class="shortcut-label">项目问题清单</strong>
            <span v-if="remaining" class="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">{{ remaining }} 待处理</span>
            <AppIcon v-else name="chevron-right" :size="14" tone="current" class="shortcut-arrow" />
          </button>
        </ProjectIssueChecklist>
      </Card>
    </div>
    <section class="production-overview" aria-labelledby="production-overview">
      <header class="page-heading overview-heading">
        <div class="overview-heading-copy">
          <h2 id="production-overview" ref="overviewHeading" tabindex="-1">生产总览</h2>
          <p class="overview-period">
            <AppIcon name="calendar" :size="16" tone="current" />
            <span>本月累计</span>
            <span class="overview-period-dates">{{ formatChineseMonth(month) }}</span>
          </p>
        </div>
        <div class="page-heading__actions overview-actions">
          <div v-if="groups.length > 1" class="overview-filter" role="group" aria-label="按产线类型查看">
            <Button size="sm" variant="ghost" :aria-pressed="activeGroup === 'all'" @click="groupFilter = 'all'">全部</Button>
            <Button size="sm" variant="ghost" v-for="group in groups" :key="group.id" :aria-pressed="activeGroup === group.id"
              @click="groupFilter = group.id">{{ group.name }}</Button>
          </div>
          <Button size="sm" variant="outline" :loading="refreshingAll" :disabled="!canRefresh || refreshingAll" @click="refresh()">刷新总览</Button>
        </div>
      </header>
      <ReportPanelState v-if="deviceSelection.error" type="error" title="产线目录读取失败" :message="rows.length ? '仍可使用上次读取的产线目录。' : '暂时无法获取产线，请重试。'" action-label="重试" @action="loadDevices({ force: true, includeLines: true })" />
      <ReportPanelState v-else-if="deviceSelection.loading || !deviceSelection.ready" type="loading" title="正在读取产线目录…" />
      <ReportPanelState v-else-if="!rows.length" title="暂无产线" />
      <div v-if="visibleGroups.length" class="overview-board">
        <section v-for="group in visibleGroups" :key="group.id" class="overview-group"
          :class="{ 'overview-group--welding': group.id === 'welding' }"
          :style="{ '--group-count': group.rows.length }" :aria-label="`${group.name}产线`">
          <header class="overview-group-heading">
            <h3><AppIcon :name="productionLineIcon(group.id)" :size="18" tone="current" />{{ group.name }}产线</h3>
          </header>
          <div class="overview-group-cards">
            <ProductionOverviewCard v-for="row in group.rows" :key="row.line.id" :row="row" :switching="switching" @enter="enterLine(row.line.id)" @retry="refresh(row.line.id)" />
          </div>
        </section>
      </div>
    </section>
  </div>
</template>

<style scoped>
.system-home { display:grid; gap:var(--space-6); min-width:0; container-type:inline-size; }
.portal-top { display:grid; grid-template-columns:minmax(0, 1fr) minmax(240px, 26%); gap:var(--space-4); }
.portal-actions { margin-block-start:var(--space-4); display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); }
.portal-enter { max-width:100%; }
.portal-enter-label { min-width:0; overflow:hidden; text-overflow:ellipsis; }
.portal-shortcut {
  display:grid; --shortcut-size:30px; grid-template-columns:var(--shortcut-size) minmax(0, 1fr) auto; align-items:center; gap:var(--space-3);
  min-width:0; padding:var(--space-2); color:var(--text-color-1); transition:background-color 120ms; text-decoration:none; border-radius:var(--card-radius);
}
.portal-shortcut:hover { background:var(--theme-hover-color); color:var(--text-color-1); }

.portal-shortcut:focus-visible { outline:var(--focus-ring-width) solid rgb(var(--primary-color)); outline-offset:var(--focus-ring-offset); }
.shortcut-icon { display:grid; place-items:center; height:var(--shortcut-size); border-radius:var(--card-radius); background:rgb(var(--primary-color) / .1); color:rgb(var(--primary-color)); }
.portal-shortcut + .portal-shortcut .shortcut-icon { background:var(--theme-hover-color); color:var(--text-color-2); }
.shortcut-label { overflow-wrap:anywhere; font-weight:600; }
.shortcut-arrow { color:var(--text-color-3); }
.portal-hero {
  background:linear-gradient(110deg, var(--card) 36%, color-mix(in srgb, rgb(var(--info-color)) 8%, var(--card)));
}
.production-overview { display:grid; gap:var(--space-4); min-width:0; }
.overview-heading-copy { display:grid; gap:var(--space-1); }
.overview-heading h2 { width:fit-content; margin:0; font-size:var(--font-section-title); font-weight:600; scroll-margin-block-start:var(--space-4); }
.overview-heading h2:focus { outline:var(--focus-ring-width) solid rgb(var(--primary-color)); outline-offset:var(--focus-offset-wide); border-radius:var(--control-radius); }
.overview-period { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-1) var(--space-2); margin:0; font-size:var(--font-auxiliary); color:var(--text-color-2); }
.overview-period-dates { color:var(--text-color-3); font-variant-numeric:tabular-nums; }
.overview-filter { display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-1); padding:var(--space-1); border:var(--border-width) solid var(--theme-border-color); border-radius:var(--card-radius); background:rgb(var(--container-bg-color)); }
.overview-filter :deep([data-slot="button"]) { height:26px; min-width:48px; font-size:var(--font-auxiliary); }
.overview-filter :deep([data-slot="button"][aria-pressed="true"]) { color:var(--secondary-foreground); background:var(--secondary); font-weight:600; }
.overview-board { display:flex; flex-wrap:wrap; align-items:flex-start; gap:var(--space-3); }
.overview-group {
  --line-accent:var(--info-color);
  --group-columns:min(var(--group-count), 2);
  display:grid; gap:var(--space-3); min-width:0; container-type:inline-size;
  flex:var(--group-columns) 1 min(100%, calc(var(--group-columns) * 256px + (var(--group-columns) - 1) * var(--space-3)));
  max-inline-size:calc(var(--group-columns) * 440px + (var(--group-columns) - 1) * var(--space-3));
}
.overview-group--welding { --line-accent:var(--warning-color); }
.overview-group-cards { display:grid; grid-template-columns:repeat(var(--group-columns), minmax(0,1fr)); gap:var(--space-3); }
.overview-group-heading { display:flex; align-items:center; gap:var(--space-3); min-width:0; padding-inline:var(--space-1); }
.overview-group-heading::after { content:""; flex:1; order:1; border-block-start:var(--border-width) solid var(--theme-border-color); }
.overview-group-heading h3 { display:flex; align-items:center; gap:var(--space-2); margin:0; font-size:var(--font-section-title); font-weight:600; }
.overview-group-heading .app-icon { color:rgb(var(--line-accent)); }
.overview-group-heading > span { order:2; font-size:var(--font-auxiliary); color:var(--text-color-3); }
@container (min-width:1060px) {
  .overview-group { --group-columns:min(var(--group-count), 3); }
}
@container (max-width:567px) {
  .overview-group-cards { grid-template-columns:minmax(0,1fr); }
}
@container (max-width:760px) {
  .portal-top { grid-template-columns:minmax(0,1fr); }
}
@container (max-width:460px) {
  .overview-actions { width:100%; justify-content:space-between; }
}
</style>
