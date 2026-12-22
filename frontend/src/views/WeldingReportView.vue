<script setup lang="ts">
import NumberField from '@/components/common/NumberField.vue'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import type { WeldingWorkpiecesReport } from '../api/generated/types.gen'
import type { WeldingQuery } from '../types/welding'
import { computed, defineAsyncComponent, nextTick, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reportAsyncError } from '../api/browserObservations.ts'
import { reportToday } from '../api/reportDates.ts'
import { REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL } from '../api/reportRequests'
import { weldingReportSource } from '../api/welding.ts'
import AppSelect from '@/components/common/AppSelect.vue'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportFeedback from '@/components/reports/ReportFeedback.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import WeldingAnalysisPanel from '@/components/welding/WeldingAnalysisPanel.vue'
import WeldingDailyWaitCard from '@/components/welding/WeldingDailyWaitCard.vue'
import WeldingMonthlyTable from '@/components/welding/WeldingMonthlyTable.vue'
import WeldingProductionCharts from '@/components/welding/WeldingProductionCharts.vue'
import WeldingWorkpieceTable from '@/components/welding/WeldingWorkpieceTable.vue'
import { useWeldingReportExport } from '../composables/useWeldingReportExport'
import { deviceSelection } from '../state/devices.ts'
import { session } from '../state/session'
import { formatChineseDate } from '../utils/dateDisplay'
import { useReportSeries } from '../composables/useReportSeries'
import { selectedLineType } from '../utils/productionLines.ts'
import { queryDateRange, sameRouteQuery } from '../utils/reportRouteState.ts'
import { weldingProductionQuery, weldingRouteQuery } from '../utils/weldingRouteState.ts'
import { weldingDisplay, weldingProcessRows } from '../utils/weldingReport'

const WeldingWorkpieceJobsDrawer = defineAsyncComponent(() => import('@/components/welding/WeldingWorkpieceJobsDrawer.vue'))
const route = useRoute()
const router = useRouter()
const today = reportToday()
const routeValues = computed(() => weldingProductionQuery(route.query, today))
const draft = reactive({ ...routeValues.value })
const report = shallowRef<WeldingWorkpiecesReport | null>(null)
const activeQuery = computed(() => report.value?.query)
const selectedWorkpiece = shallowRef<{ serial: string; lineId: string; query: WeldingQuery; snapshotVersion?: string | null }>()
const manualRefresh = shallowRef(false)
const actionError = ref('')
const dataTab = ref<'workpieces' | 'monthly'>('workpieces')
const monthlyCount = ref(0)

const { exporting, exportError, retryLabel, exportReport, retryExport } = useWeldingReportExport(activeQuery)
const sourceEnabled = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.enabled !== false)
const lineName = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id)?.name || '小组立焊接线')
let appliedLine = ''
const pageActive = ref(true)
const auxiliary = shallowRef<{ lineId: string; projectNo: string; deviceNo: string; refresh: number }>()
function readAuxiliary(lineId: string, values: WeldingQuery, force: boolean) {
  const projectNo = values.project_no || ''
  const deviceNo = String(values.device_no ?? '')
  const previous = auxiliary.value
  if (force || previous?.lineId !== lineId || previous.projectNo !== projectNo || previous.deviceNo !== deviceNo) {
    auxiliary.value = { lineId, projectNo, deviceNo, refresh: force ? (previous?.refresh ?? 0) + 1 : previous?.refresh ?? 0 }
  }
}
const requested = shallowRef<WeldingQuery>(routeValues.value)
const revision = ref(0)
let pushRoute = false

function queryKey(values: WeldingQuery) {
  return JSON.stringify([deviceSelection.id, weldingProductionQuery(weldingRouteQuery({}, values), today)])
}
const filtersDirty = computed(() => !queryDateRange({ start: draft.start, end: draft.end })
  || queryKey({ ...draft, page: 1 }) !== queryKey({ ...(activeQuery.value ?? routeValues.value), page: 1 }))
const analysisScope = computed(() => {
  const values = activeQuery.value
  return values ? JSON.stringify([appliedLine, values.start, values.end, String(values.device_no ?? ''), values.project_no || '']) : ''
})
watch(analysisScope, () => { selectedWorkpiece.value = undefined })
watch(dataTab, tab => {
  if (tab === 'monthly') nextTick(() => window.dispatchEvent(new Event('resize'))).catch(reportAsyncError)
})

const appliedLabel = computed(() => {
  const values = activeQuery.value
  if (!values) return ''
  const device = values.device_no ?? ''
  return [
    `${formatChineseDate(values.start)} 至 ${formatChineseDate(values.end)}`,
    device === '' ? '全部设备' : `设备 ${device}`,
    values.project_no ? `项目 ${values.project_no}` : '全部项目',
  ].join(' · ')
})

const processColors = ['#0d9488', '#0284c7', '#d97706', '#7c3aed', '#64748b']
const processBar = computed(() => {
  if (!report.value) return []
  const total = report.value.summary.weld_length_m
  if (total <= 0) return []
  return weldingProcessRows(report.value.summary)
    .flatMap((row, index) => row.length !== null && row.length > 0
      ? [{ ...row, length: row.length, pct: (row.length / total) * 100, color: processColors[index] ?? '#64748b' }]
      : [])
})

const wrapStats = computed(() => {
  if (!report.value) return { length: 0, pct: null as number | null }
  const total = report.value.summary.weld_length_m
  const wrap = report.value.summary.wrap_length_m
  return { length: wrap, pct: total > 0 ? (wrap / total) * 100 : null }
})

const available = computed(() => sourceEnabled.value && selectedLineType(deviceSelection.items, deviceSelection.id) === 'welding')
const { data, loading: fetching, error, refetch } = useReportSeries<WeldingWorkpiecesReport>(
  () => weldingReportSource('workpieces', requested.value, deviceSelection.id),
  () => revision.value, () => pageActive.value && available.value,
  ({ query }) => query.start === today && query.end === today && query.device_no == null && !query.project_no
    ? REPORT_ANALYSIS_SOURCE_CHECK_INTERVAL : false,
)
const loading = computed(() => fetching.value && (manualRefresh.value || !data.value))

function read(values: WeldingQuery, force = false, syncRoute = true) {
  if (loading.value && queryKey(requested.value) === queryKey(values)) return
  pushRoute = syncRoute
  manualRefresh.value = force
  readAuxiliary(deviceSelection.id, values, force)
  if (force) revision.value++
  else if (error.value && queryKey(requested.value) === queryKey(values)) return refetch()
  requested.value = values
}

function checkCurrentReport(): boolean {
  if (!activeQuery.value || !pageActive.value || appliedLine !== deviceSelection.id || loading.value) return false
  if (queryKey(requested.value) !== queryKey(activeQuery.value)) return false
  refetch().catch(reportAsyncError)
  return true
}

function submit() {
  const range = queryDateRange({ start: draft.start, end: draft.end })
  if (!range) {
    actionError.value = '请选择有效日期区间，最长366天'
    return
  }
  actionError.value = ''
  const force = !filtersDirty.value
  const page = force ? activeQuery.value?.page ?? 1 : 1
  return read({ ...draft, ...range, page }, force)
}

async function applyPeriod() {
  await nextTick()
  if (!loading.value) await submit()
}

function retryReport() {
  return read(requested.value, true, pushRoute)
}

function changePage(page: number) {
  if (activeQuery.value) return read({ ...activeQuery.value, page })
}

function openWorkpiece(serial: string) {
  if (activeQuery.value && appliedLine === deviceSelection.id) {
    selectedWorkpiece.value = {
      serial, lineId: appliedLine, query: activeQuery.value,
      snapshotVersion: report.value?.workpiece_snapshot_version,
    }
  }
}

function refreshWorkpieceReport() {
  if (checkCurrentReport()) selectedWorkpiece.value = undefined
}

function restoreRouteState() {
  if (!pageActive.value || (route.name && route.name !== 'welding-report')) return
  if (!available.value || appliedLine !== deviceSelection.id) report.value = null
  if (!available.value) { auxiliary.value = undefined; return }
  const values = routeValues.value
  if (auxiliary.value?.lineId === deviceSelection.id && queryKey(requested.value) === queryKey(values)) return
  Object.assign(draft, values)
  pushRoute = false
  manualRefresh.value = false
  readAuxiliary(deviceSelection.id, values, false)
  requested.value = values
}
watch(() => JSON.stringify([route.name, available.value, deviceSelection.id, routeValues.value]), restoreRouteState, { immediate: true })
watch([data, fetching], async ([value, pending]) => {
  if (!pending) manualRefresh.value = false
  if (!pageActive.value || !available.value || !value || error.value) return
  appliedLine = deviceSelection.id
  if (pending) { report.value ??= value; return }
  report.value = value
  const query = weldingRouteQuery(route.query, weldingProductionQuery(weldingRouteQuery({}, value.query), today))
  if (!sameRouteQuery(query, route.query)) {
    if (pushRoute) await router.push({ query })
    else await router.replace({ query })
  }
}, { immediate: true })
useReportLifecycle(pageActive, restoreRouteState, () => { selectedWorkpiece.value = undefined })
</script>

<template>
  <div class="wd-page">
    <!-- 紧凑顶部标题与筛选栏（复用 DualDateRangePicker + AppSelect，无「全部项目」输入框） -->
    <header class="wd-hero">
      <div class="wd-hero-left">
        <h1>焊接生产报表</h1>
        <span class="wd-line-chip"><i aria-hidden="true" />{{ lineName }}</span>
      </div>

      <div v-if="sourceEnabled" class="wd-query-bar" role="search" aria-label="焊接报表查询">
        <DualDateRangePicker
          v-model:start-date="draft.start"
          v-model:end-date="draft.end"
          :anchor-date="today"
          :disabled="loading"
          @apply="applyPeriod"
          @validation-error="actionError = $event"
        />
        <div class="wd-dev-select">
          <NumberField
            v-if="report?.meta.pending_metrics?.device_directory"
            :model-value="draft.device_no === '' ? null : Number(draft.device_no)"
            :min="0"
            :step="1"
            aria-label="设备编号"
            @update:model-value="draft.device_no = $event ?? ''"
          />
          <AppSelect v-else v-model="draft.device_no" aria-label="设备">
            <option value="">全部设备</option>
            <option v-for="device in report?.meta.devices || []" :key="device" :value="device">设备 {{ device }}</option>
          </AppSelect>
        </div>
        <button
          type="button"
          class="wd-btn-primary"
          :disabled="loading"
          @click="submit"
        >
          {{ loading ? '更新中…' : '更新报表' }}
        </button>
        <div class="wd-export">
          <ReportExportMenu :disabled="!report || loading" :loading="exporting" @select="exportReport" />
        </div>
      </div>
    </header>

    <!-- 状态与异常反馈 -->
    <div v-if="filtersDirty && sourceEnabled && !loading" class="wd-dirty-note" role="status">
      {{ report ? `筛选条件已修改，仍显示上次结果（${appliedLabel}）` : '所选筛选条件尚未应用' }}
    </div>
    <ReportFeedback
      v-if="!sourceEnabled"
      title="焊接数据库尚未启用"
      :message="session.user?.role === 'admin' ? '请先保存数据库连接参数并启用小组立焊接线。' : '请联系管理员启用焊接数据库后再查看。'"
      :action-label="session.user?.role === 'admin' ? '配置数据库' : undefined"
      @action="router.push('/admin/settings/database')"
    />
    <ReportFeedback v-else-if="error" type="error" title="焊接数据读取失败" :message="error" action-label="重试" @action="retryReport" />
    <ReportPanelState v-else-if="loading && !report" type="loading" class="rounded-xl border bg-card shadow-sm" title="正在读取焊接数据" />
    <ReportDataStatus v-if="sourceEnabled && !error && report" status-only :meta="report.meta" />
    <ReportFeedback v-if="exportError" type="error" title="导出未完成" :message="exportError" :action-label="retryLabel" dismissible @action="retryExport" @dismiss="exportError = ''" />
    <ReportFeedback v-if="actionError" type="error" title="操作未完成" :message="actionError" dismissible @dismiss="actionError = ''" />

    <!-- ① 差异化顶部骨架：左产出总览（含工艺堆叠条 + 3项细分） | 右当日稼动率与等待 -->
    <section v-if="report && activeQuery" class="wd-hero-split welding-report-kpis" :aria-label="`焊接生产指标，${appliedLabel}`">
      <article class="wd-output-hero">
        <div class="wd-output-body">
          <div class="wd-output-top">
            <div>
              <div class="wd-output-kicker">焊接总长度</div>
              <div class="wd-output-main-val">
                <strong>{{ weldingDisplay(report.summary.weld_length_m, 'weld_length_m', 1) }}</strong>
                <span>m</span>
              </div>
            </div>
            <div class="wd-output-rate">
              <small>单位工时产出</small>
              <b v-if="report.summary.output_per_hour != null">
                {{ weldingDisplay(report.summary.output_per_hour, 'output_per_hour', 1) }} <span>m/h</span>
              </b>
              <b v-else class="is-muted">未记录</b>
            </div>
          </div>

          <div v-if="processBar.length" class="wd-stack-wrap">
            <div class="wd-stack-bar" aria-label="工艺长度构成">
              <span
                v-for="seg in processBar"
                :key="seg.key"
                :style="{ width: `${seg.pct.toFixed(1)}%`, background: seg.color }"
                :title="`${seg.name} ${weldingDisplay(seg.length, 'weld_length_m', 1)} m（${seg.pct.toFixed(1)}%）`"
              />
            </div>
            <div class="wd-stack-legend">
              <span v-for="seg in processBar" :key="seg.key">
                <i :style="{ background: seg.color }" aria-hidden="true" />{{ seg.name }} <b>{{ seg.pct.toFixed(1) }}%</b>
              </span>
            </div>
          </div>
        </div>

        <div class="wd-hero-subgrid">
          <div class="wd-hero-sub">
            <span class="wd-sub-lbl">焊接件数</span>
            <span class="wd-sub-val">{{ weldingDisplay(report.summary.involved_part_count, 'involved_part_count', 0) }}<small>件</small></span>
            <span class="wd-sub-foot">{{ weldingDisplay(report.summary.job_count, 'job_count') }} 条作业</span>
          </div>
          <div class="wd-hero-sub">
            <span class="wd-sub-lbl">焊接时间</span>
            <span class="wd-sub-val">{{ weldingDisplay(report.summary.working_hours, 'working_hours', 1) }}<small>h</small></span>
            <span class="wd-sub-foot">参与设备 {{ weldingDisplay(report.summary.device_count, 'device_count', 0) }} 台</span>
          </div>
          <div class="wd-hero-sub">
            <span class="wd-sub-lbl">包角焊占比</span>
            <span class="wd-sub-val">{{ wrapStats.pct !== null ? wrapStats.pct.toFixed(1) : '—' }}<small v-if="wrapStats.pct !== null">%</small></span>
            <span class="wd-sub-foot">{{ weldingDisplay(wrapStats.length, 'weld_length_m', 1) }} m</span>
          </div>
        </div>
      </article>

      <WeldingDailyWaitCard
        v-if="auxiliary"
        :line-id="appliedLine"
        :day="activeQuery.end"
        :devices="report.meta.devices"
        :refresh="auxiliary.refresh"
        :active="pageActive"
      />
    </section>

    <!-- ② 近 7 天双轴焊接趋势 + 项目焊接产出 + 焊接工艺长度占比 -->
    <WeldingProductionCharts
      v-if="auxiliary"
      v-bind="auxiliary"
      :active="pageActive"
      :report="report"
      :applied-label="appliedLabel"
      :today="today"
    />

    <!-- ③ 单卡双 Tab 数据控制台（统一 lr-dt 表格与 lr-pager 分页） -->
    <section v-if="report && activeQuery" class="wd-console">
      <div class="wd-console-hd">
        <div class="wd-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            :aria-selected="dataTab === 'workpieces'"
            class="wd-tab"
            :class="{ active: dataTab === 'workpieces' }"
            @click="dataTab = 'workpieces'"
          >
            焊接工件明细 <span class="wd-tab-cnt">{{ report.total }}</span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="dataTab === 'monthly'"
            class="wd-tab"
            :class="{ active: dataTab === 'monthly' }"
            @click="dataTab = 'monthly'"
          >
            近 12 个月生产统计 <span v-if="monthlyCount" class="wd-tab-cnt">{{ monthlyCount }}</span>
          </button>
        </div>
        <span class="wd-console-meta">
          {{ dataTab === 'workpieces' ? '点击任意行查看工件作业' : '按月统计 · 可跨月去重工件' }}
        </span>
      </div>

      <div v-show="dataTab === 'workpieces'">
        <div v-if="report.workpiece_jobs_limited" class="wd-limit-note" role="status">
          部分工件的作业未纳入明细快照，可缩小查询范围后查看
        </div>
        <ReportPanelState
          v-if="!report.items.length"
          title="当前条件下暂无焊接工件"
          message="可在上方调整日期或设备。"
          class="wd-empty-panel"
        />
        <WeldingWorkpieceTable
          v-else
          :items="report.items"
          :total="report.total"
          :page="report.query.page"
          :page-size="report.query.page_size"
          @page="changePage"
          @open="openWorkpiece($event.serial_number)"
        />
      </div>

      <div v-show="dataTab === 'monthly'">
        <WeldingMonthlyTable
          v-if="auxiliary"
          v-bind="auxiliary"
          :active="pageActive"
          embedded
          @update:count="monthlyCount = $event"
        />
      </div>
    </section>

    <!-- ④ 统一智能分析（已接入 CuttingAnalysisBrief 趋势参考框与衍生指标） -->
    <WeldingAnalysisPanel
      v-if="report"
      :key="analysisScope"
      :report="report"
      :line-id="appliedLine"
      :busy="loading"
      :active="pageActive"
      @refresh-report="checkCurrentReport"
    />
  </div>

  <WeldingWorkpieceJobsDrawer
    v-if="selectedWorkpiece && selectedWorkpiece.lineId === deviceSelection.id"
    :key="selectedWorkpiece.serial"
    v-bind="selectedWorkpiece"
    :report-busy="loading"
    @close="selectedWorkpiece = undefined"
    @refresh-report="refreshWorkpieceReport"
  />
</template>

<style scoped>
.wd-page {
  --wp-card: light-dark(#ffffff, #1c1c1f);
  --wp-muted: light-dark(#f9fafb, #222226);
  --wp-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --wp-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --wp-fg: light-dark(#111827, #f3f3f5);
  --wp-fg-2: light-dark(#374151, #d4d4d8);
  --wp-fg-3: light-dark(#64748b, #9ca3af);
  --wp-fg-4: light-dark(#94a3b8, #6b7280);
  --wp-teal: light-dark(#0d9488, #2dd4bf);
  --wp-teal-text: light-dark(#0f766e, #5eead4);
  --wp-amber-text: light-dark(#b45309, #fbbf24);
  --wp-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .14));
  --wp-btn-bg: light-dark(#111827, #f3f3f5);
  --wp-btn-fg: light-dark(#ffffff, #111827);
  --wp-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 32px;
  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}

.wd-hero { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.wd-hero-left { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.wd-hero h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: -0.02em; color: var(--wp-fg); }
.wd-line-chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 500; color: var(--wp-fg-3); }
.wd-line-chip i { width: 6px; height: 6px; border-radius: 99px; background: var(--wp-teal); }

.wd-query-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.wd-query-bar :deep(.drp-trigger) { height: 32px; }
.wd-dev-select { min-width: 112px; --control-height: 32px; }
.wd-dev-select :deep(button) { height: 32px; border-radius: 8px; font-size: 12.5px; }
.wd-export { --control-height: 32px; min-width: 108px; flex-shrink: 0; }
.wd-btn-primary {
  appearance: none;
  border: 0;
  background: var(--wp-btn-bg);
  color: var(--wp-btn-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  height: 32px;
  padding: 0 13px;
  border-radius: 8px;
  cursor: pointer;
  white-space: nowrap;
}
.wd-btn-primary:hover:not(:disabled) { opacity: 0.9; }
.wd-btn-primary:disabled { opacity: 0.55; cursor: not-allowed; }

.wd-dirty-note {
  padding: 8px 14px;
  border-radius: 10px;
  font-size: 12.5px;
  background: var(--wp-amber-soft);
  color: var(--wp-amber-text);
}

/* ① 差异化顶部骨架 */
.wd-hero-split {
  display: grid;
  grid-template-columns: minmax(0, 1.52fr) minmax(320px, 1fr);
  gap: 14px;
  align-items: stretch;
}
.wd-output-hero {
  background: var(--wp-card);
  border: 1px solid var(--wp-border);
  border-radius: 14px;
  box-shadow: var(--wp-shadow);
  padding: 20px 22px 18px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 18px;
  min-width: 0;
}
.wd-output-body { display: flex; flex-direction: column; gap: 16px; }
.wd-output-top { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.wd-output-kicker { font-size: 12px; color: var(--wp-fg-3); font-weight: 500; margin-bottom: 5px; }
.wd-output-main-val { display: flex; align-items: baseline; gap: 6px; line-height: 1; }
.wd-output-main-val strong { font-size: 32px; font-weight: 700; letter-spacing: -0.03em; color: var(--wp-fg); }
.wd-output-main-val span { font-size: 14px; color: var(--wp-fg-3); font-weight: 500; }
.wd-output-rate { text-align: right; display: grid; gap: 2px; }
.wd-output-rate small { font-size: 11.5px; color: var(--wp-fg-3); }
.wd-output-rate b { font-size: 15px; font-weight: 650; color: var(--wp-teal-text); }
.wd-output-rate b span { font-size: 12px; font-weight: 500; color: var(--wp-fg-3); }
.wd-output-rate b.is-muted { color: var(--wp-fg-3); font-weight: 500; font-size: 13px; }

.wd-stack-bar { height: 8px; border-radius: 99px; overflow: hidden; display: flex; gap: 2px; }
.wd-stack-bar > span { height: 100%; border-radius: 2px; }
.wd-stack-legend { display: flex; flex-wrap: wrap; gap: 8px 14px; margin-top: 9px; font-size: 11.5px; color: var(--wp-fg-3); }
.wd-stack-legend span { display: inline-flex; align-items: center; gap: 5px; }
.wd-stack-legend i { width: 6px; height: 6px; border-radius: 2px; display: inline-block; flex: none; }
.wd-stack-legend b { color: var(--wp-fg-2); font-weight: 600; }

.wd-hero-subgrid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-top: 1px solid var(--wp-border);
  padding-top: 15px;
}
.wd-hero-sub { padding: 0 16px; display: grid; gap: 3px; }
.wd-hero-sub:first-child { padding-left: 0; }
.wd-hero-sub + .wd-hero-sub { border-left: 1px solid var(--wp-border); }
.wd-sub-lbl { font-size: 11.5px; color: var(--wp-fg-3); font-weight: 500; }
.wd-sub-val { font-size: 20px; font-weight: 650; color: var(--wp-fg); letter-spacing: -0.02em; line-height: 1.2; }
.wd-sub-val small { font-size: 12px; color: var(--wp-fg-3); font-weight: 450; margin-left: 3px; }
.wd-sub-foot { font-size: 11.5px; color: var(--wp-fg-4); }

/* ③ 单卡双 Tab 数据控制台 */
.wd-console {
  background: var(--wp-card);
  border: 1px solid var(--wp-border);
  border-radius: 14px;
  box-shadow: var(--wp-shadow);
  overflow: hidden;
  min-width: 0;
}
.wd-console-hd {
  padding: 0 18px;
  min-height: 48px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--wp-border);
}
.wd-tabs { display: flex; align-items: stretch; gap: 20px; height: 48px; }
.wd-tab {
  appearance: none;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  padding: 0 2px;
  font: inherit;
  font-size: 13.5px;
  font-weight: 550;
  color: var(--wp-fg-3);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.wd-tab:hover { color: var(--wp-fg); }
.wd-tab.active { color: var(--wp-fg); font-weight: 650; border-bottom-color: var(--wp-fg); }
.wd-tab-cnt {
  font-size: 11.5px;
  font-weight: 550;
  color: var(--wp-fg-3);
  background: var(--wp-muted);
  border: 1px solid var(--wp-border);
  padding: 0 6px;
  border-radius: 99px;
  height: 18px;
  display: inline-flex;
  align-items: center;
}
.wd-console-meta { font-size: 12px; color: var(--wp-fg-3); }
.wd-limit-note { padding: 8px 18px; background: var(--wp-amber-soft); color: var(--wp-amber-text); font-size: 12px; }
.wd-empty-panel { border: 0; margin: 0; }

@media (max-width: 1120px) {
  .wd-hero-split { grid-template-columns: 1fr; }
}
</style>
