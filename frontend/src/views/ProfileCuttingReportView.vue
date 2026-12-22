<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import { useReportLifecycle } from '../composables/useReportLifecycle'
import { computed, nextTick, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { ProfileTask, ProfileCuttingReport } from '../api/generated/types.gen'
import { profileReportSource } from '../api/profileCutting.ts'
import { reportToday } from '../api/reportDates.ts'
import { reportAsyncError } from '../api/browserObservations'
import { useReportSeries } from '../composables/useReportSeries'
import DualDateRangePicker from '@/components/reports/DualDateRangePicker.vue'
import ProfileCuttingAnalysisPanel from '@/components/profile-cutting/ProfileCuttingAnalysisPanel.vue'
import ProfileMachineTimeline from '@/components/profile-cutting/ProfileMachineTimeline.vue'
import { coverageLabel, machineTime } from '../utils/profileCuttingChart.ts'
import ProfileCuttingMonthly from '@/components/profile-cutting/ProfileCuttingMonthly.vue'
import ProfileCuttingTrend from '@/components/profile-cutting/ProfileCuttingTrend.vue'
import ReportDataStatus from '@/components/reports/ReportDataStatus.vue'
import ReportPanelState from '@/components/reports/ReportPanelState.vue'
import { useDeviceSwitchQuery } from '../composables/useDeviceSwitchQuery.ts'
import { deviceSelection } from '../state/devices.ts'
import { session } from '../state/session'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { mergeOwnedQuery, profileReportQuery, sameRouteQuery } from '../utils/reportRouteState.ts'

const route = useRoute()
const router = useRouter()
const reportPath = route.path
const activeLine = computed(() => deviceSelection.items.find(
  line => line.id === deviceSelection.id && line.type === 'profile_cutting',
))
const pageActive = shallowRef(true)
const today = shallowRef(reportToday())
useReportLifecycle(pageActive, () => { today.value = reportToday() })

const initial = profileReportQuery(route.query, today.value)
const statusLabels = { active: '加工中', completed: '已完成', exception: '异常' }
type TaskFilter = ProfileCuttingReport['task_status']

const draft = reactive({ start: initial.start, end: initial.end })
const filters = shallowRef(initial)
const monthlyRevision = shallowRef(0)
const report = shallowRef<ProfileCuttingReport | null>(null)
const dataTab = ref<'tasks' | 'monthly'>('tasks')
const monthlyCount = ref(0)
const selectedTask = shallowRef<ProfileTask | null>(null)
const drawerOpen = computed({
  get: () => selectedTask.value !== null,
  set: (value: boolean) => { if (!value) selectedTask.value = null },
})

const datesChanged = computed(() => draft.start !== report.value?.start || draft.end !== report.value.end)
const appliedPeriod = computed(() => {
  const value = report.value
  return !value ? '' : value.start === value.end ? value.start : `${value.start} 至 ${value.end}`
})
let writtenQueryPath = ''

const num1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num0 = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

useDeviceSwitchQuery('profile-cutting-report', () => ({
  start: report.value?.start, end: report.value?.end, page: undefined, task_status: undefined,
}))

watch(dataTab, tab => {
  if (tab === 'monthly') nextTick(() => window.dispatchEvent(new Event('resize'))).catch(reportAsyncError)
})

watch([() => route.fullPath, pageActive], ([path, active]) => {
  const internal = path === writtenQueryPath
  writtenQueryPath = ''
  if (!active || internal || route.path !== reportPath) return
  const { start, end, page, task_status } = profileReportQuery(route.query, today.value)
  if (start === filters.value.start && end === filters.value.end && page === filters.value.page && task_status === filters.value.task_status) return
  Object.assign(draft, { start, end })
  filters.value = { start, end, page, task_status }
})

const { data, loading: fetching, error, refetch } = useReportSeries<ProfileCuttingReport>(
  () => profileReportSource(activeLine.value?.id ?? '', filters.value),
  () => monthlyRevision.value, () => pageActive.value && !!activeLine.value?.enabled,
)
const manual = shallowRef(false)
const loading = computed(() => fetching.value && (manual.value || !data.value))
watch(() => activeLine.value?.id, () => { report.value = null; selectedTask.value = null })
watch([data, fetching], async ([result, pending]) => {
  if (!pending) manual.value = false
  if (!pageActive.value || !activeLine.value?.enabled || !result || error.value) return
  if (pending) { report.value ??= result; return }
  const lastPage = Math.max(1, Math.ceil(result.task_total / result.page_size))
  if (filters.value.page > lastPage) {
    filters.value = { ...filters.value, page: lastPage }
    return
  }
  report.value = result
  const appliedQuery = mergeOwnedQuery(route.query, ['start', 'end', 'page', 'task_status'], {
    start: result.start, end: result.end, task_status: result.task_status ?? undefined, page: result.page > 1 ? result.page : undefined,
  })
  if (route.path === reportPath && !sameRouteQuery(route.query, appliedQuery)) {
    writtenQueryPath = router.resolve({ query: appliedQuery }).fullPath
    await router.replace({ query: appliedQuery })
  }
}, { immediate: true })

function submit() {
  if (draft.start === filters.value.start && draft.end === filters.value.end) reload()
  else filters.value = { ...draft, task_status: null, page: 1 }
}

async function applyPeriod() {
  await nextTick()
  if (!loading.value) submit()
}

function changePage(page: number, status = report.value?.task_status ?? null) {
  if (loading.value || !report.value) return
  filters.value = { start: report.value.start, end: report.value.end, page, task_status: status }
}

function reload() {
  manual.value = true
  monthlyRevision.value += 1
}

function refreshAnalysisSource() {
  const value = report.value
  if (loading.value || !value || filters.value.start !== value.start || filters.value.end !== value.end) return
  return refetch()
}

const kpiState = computed(() => {
  const val = report.value
  if (!val) return null
  const { lot_count, hole_count, cut_length_m, activity } = val.summary
  const observed = activity.utilization !== null
  const sampled = Boolean(val.last_sample || observed || lot_count || activity.completed_parts)
  return {
    sampled,
    observed,
    partLen: sampled && activity.part_length_m != null ? num1.format(activity.part_length_m) : '—',
    cutLen: cut_length_m != null ? `整料切割 ${num1.format(cut_length_m)} m` : '整料切割 —',
    holeText: sampled && hole_count != null ? `开孔 ${num0.format(hole_count)} 个` : '',
    lotCount: sampled ? num0.format(lot_count) : '—',
    partsFoot: `完工零件 ${num0.format(activity.completed_parts)} 件 · 在制 ${num0.format(val.active_count)} 份`,
    running: observed ? machineTime(activity.running) : '—',
    observedTop: observed ? `有效采集 ${machineTime(activity.observed_seconds)}` : '',
    runFoot: observed ? `待机 ${machineTime(activity.idle)} · 暂停 ${machineTime(activity.paused)}` : '无有效采集区间',
    util: observed && activity.utilization != null ? activity.utilization.toFixed(1) : '—',
    covFoot: `覆盖率 ${coverageLabel(activity.coverage)}`,
    lastSampleClock: val.last_sample ? val.last_sample.slice(11, 16) : '',
  }
})

const maxTaskCut = computed(() => Math.max(1, ...(report.value?.tasks ?? []).map(t => t.cut_length_m ?? 0)))
const taskPageStart = computed(() => report.value ? (report.value.page - 1) * report.value.page_size : 0)
const taskTotalPages = computed(() => report.value ? Math.max(1, Math.ceil(report.value.task_total / report.value.page_size)) : 1)
const visibleTaskPages = computed<(number | '...')[]>(() => {
  const count = taskTotalPages.value
  const current = report.value?.page ?? 1
  if (count <= 7) return Array.from({ length: count }, (_, i) => i + 1)
  const pages: (number | '...')[] = [1]
  if (current > 3) pages.push('...')
  for (let p = Math.max(2, current - 1); p <= Math.min(count - 1, current + 1); p++) pages.push(p)
  if (current < count - 2) pages.push('...')
  pages.push(count)
  return pages
})

function barWidth(value: number | null) {
  if (value == null || value <= 0) return '0%'
  return `${Math.max(4, Math.min(100, (value / maxTaskCut.value) * 100)).toFixed(1)}%`
}

function compactTime(value: string | null) {
  if (!value) return '—'
  const clean = value.replace('T', ' ')
  return clean.length >= 16 ? clean.slice(0, 16) : clean
}

function taskStatusLabel(row: ProfileTask) {
  if (row.status === 'exception') return row.needs_review ? '待核对' : '异常'
  return row.carried ? '结转在制' : statusLabels[row.status]
}

const drawerFields = computed(() => {
  const row = selectedTask.value
  if (!row) return []
  return [
    ['船名', row.ship_name ?? '—'],
    ['船号', row.ship_no ?? '—'],
    ['分段号', row.section_no ?? '—'],
    ['任务名称', row.task_names.join('、') || '—'],
    ['套料号', row.lot_no],
    ['状态', taskStatusLabel(row)],
    ['本期完工', `${row.period_parts} 件`],
    ['总件数', row.part_count != null ? `${row.part_count} 件` : '—'],
    ['累计完工', row.completed_parts != null ? `${row.completed_parts} 件` : '—'],
    ['剩余件数', row.remaining_parts != null ? `${row.remaining_parts} 件` : '—'],
    ['完成率', row.completion_percent != null ? `${row.completion_percent.toFixed(1)}%` : '—'],
    ['整料切割', row.cut_length_m != null ? `${num1.format(row.cut_length_m)} m` : '—'],
    ['开孔数', row.hole_count != null ? `${row.hole_count} 个` : '—'],
    ['最近任务记录', formatChineseDateTime(row.last_seen)],
    ['开始时间（北京时间）', formatChineseDateTime(row.started_at, '—')],
    ['结束时间（北京时间）', formatChineseDateTime(row.completed_at, '—')],
  ]
})

function handleRowKeydown(event: KeyboardEvent, row: ProfileTask) {
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  selectedTask.value = row
}
</script>

<template>
  <div class="pc-page">
    <!-- 紧凑页头 -->
    <header class="pc-hero">
      <div class="pc-hero-left">
        <h1>型材切割生产报表</h1>
        <span class="pc-line-chip"><i aria-hidden="true" />{{ activeLine?.name || '型材切割线' }}</span>
      </div>

      <div v-if="activeLine?.enabled" class="pc-query-bar" role="search" aria-label="型材切割查询条件">
        <DualDateRangePicker
          v-model:start-date="draft.start"
          v-model:end-date="draft.end"
          :anchor-date="today"
          :disabled="loading"
          @apply="applyPeriod"
        />
        <button type="button" class="pc-btn-primary" :disabled="loading" @click="submit">
          {{ loading ? '更新中…' : '更新报表' }}
        </button>
      </div>
    </header>

    <div v-if="datesChanged && activeLine?.enabled && !loading && report" class="pc-dirty-note" role="status">
      日期条件已修改，仍显示上次结果（{{ appliedPeriod }}）
    </div>

    <ReportPanelState
      v-if="!activeLine?.enabled"
      title="型材切割数据源未连接"
      :message="session.user?.role === 'admin' ? '接入数据源后，这里会自动显示生产数据。' : '请联系管理员接入数据源后再查看。'"
      :action-label="session.user?.role === 'admin' ? '数据库配置' : undefined"
      @action="router.push({ name: 'database' })"
    />
    <template v-else>
      <ReportPanelState v-if="error" type="error" title="读取型材切割报表失败" :message="error" action-label="重试" @action="reload" />
      <ReportPanelState v-else-if="loading && !report" type="loading" title="正在读取型材切割报表…" />
      <ReportDataStatus v-if="!error && report" status-only :meta="report.meta" />

      <template v-if="report && kpiState">
        <!-- ① 差异化顶部骨架：4 大核心 KPI（切割长度 → 任务数 → 运行时长 → 稼动率）+ 全宽 24h 设备状态时间轴 -->
        <section class="pc-card" aria-label="设备运行与当日产出">
          <header class="pc-card-hd">
            <div class="pc-hd-title">
              <h2>设备运行与当日产出</h2>
              <span v-if="kpiState.lastSampleClock" class="pc-hd-meta">最后采集 {{ kpiState.lastSampleClock }}</span>
            </div>
            <span v-if="report.summary.activity.abnormal_parts" class="pc-warn-chip">
              异常完成 {{ report.summary.activity.abnormal_parts }} 件
            </span>
          </header>

          <div class="pc-kpi-strip">
            <div class="pc-kpi-cell is-primary">
              <div class="pc-kpi-top"><span>切割长度</span><span v-if="kpiState.holeText">{{ kpiState.holeText }}</span></div>
              <div class="pc-kpi-val"><strong>{{ kpiState.partLen }}</strong><small v-if="kpiState.partLen !== '—'">m</small></div>
              <div class="pc-kpi-foot">{{ kpiState.cutLen }}</div>
            </div>
            <div class="pc-kpi-cell">
              <div class="pc-kpi-top"><span>任务数</span></div>
              <div class="pc-kpi-val"><strong>{{ kpiState.lotCount }}</strong><small v-if="kpiState.lotCount !== '—'">份</small></div>
              <div class="pc-kpi-foot">{{ kpiState.partsFoot }}</div>
            </div>
            <div class="pc-kpi-cell">
              <div class="pc-kpi-top"><span>运行时长</span><span v-if="kpiState.observedTop">{{ kpiState.observedTop }}</span></div>
              <div class="pc-kpi-val"><strong>{{ kpiState.running }}</strong></div>
              <div class="pc-kpi-foot">{{ kpiState.runFoot }}</div>
            </div>
            <div class="pc-kpi-cell is-teal">
              <div class="pc-kpi-top"><span>稼动率</span></div>
              <div class="pc-kpi-val"><strong>{{ kpiState.util }}</strong><small v-if="kpiState.util !== '—'">%</small></div>
              <div class="pc-kpi-foot">{{ kpiState.covFoot }}</div>
            </div>
          </div>

          <ProfileMachineTimeline :report="report" embedded />
        </section>

        <FeedbackAlert v-if="report.summary.activity.unidentified_samples" severity="warning">
          {{ report.summary.activity.unidentified_samples }} 条零件状态记录缺少套料号或零件号，未计入件数和切割长度。
        </FeedbackAlert>
        <FeedbackAlert v-if="report.summary.review_count" severity="warning">
          {{ report.summary.review_count }} 份原料有待核对指标，对应数值暂缓计入汇总。
        </FeedbackAlert>

        <!-- ② 双栏统一渐变趋势图 -->
        <section class="pc-charts-grid">
          <ProfileCuttingTrend kind="production" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="loading && manual" />
          <ProfileCuttingTrend kind="processing" :rows="report.trend" :hourly="report.granularity === 'hour'" :busy="loading && manual" />
        </section>

        <!-- ③ 单卡双 Tab 数据控制台（套料生产明细 8 列无截断 + 近 12 个月统计） -->
        <section class="pc-card">
          <div class="pc-console-hd">
            <div class="pc-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                :aria-selected="dataTab === 'tasks'"
                class="pc-tab"
                :class="{ active: dataTab === 'tasks' }"
                @click="dataTab = 'tasks'"
              >
                套料生产明细 <span class="pc-tab-cnt">{{ report.task_total }}</span>
              </button>
              <button
                type="button"
                role="tab"
                :aria-selected="dataTab === 'monthly'"
                class="pc-tab"
                :class="{ active: dataTab === 'monthly' }"
                @click="dataTab = 'monthly'"
              >
                近 12 个月生产统计 <span v-if="monthlyCount" class="pc-tab-cnt">{{ monthlyCount }}</span>
              </button>
            </div>

            <div v-if="dataTab === 'tasks'" class="pc-filter-pills" role="group" aria-label="任务状态">
              <button
                type="button"
                class="pc-fpill"
                :class="{ active: !report.task_status }"
                :disabled="loading"
                @click="changePage(1, null)"
              >
                全部
              </button>
              <button
                v-for="(label, key) in statusLabels"
                :key="key"
                type="button"
                class="pc-fpill"
                :class="{ active: report.task_status === key }"
                :disabled="loading"
                @click="changePage(1, key as TaskFilter)"
              >
                {{ label }}<span v-if="key === 'exception' && report.exception_count" class="pc-fpill-cnt">{{ report.exception_count }}</span>
              </button>
            </div>
            <span v-else class="pc-hd-meta">按月汇总</span>
          </div>

          <div v-show="dataTab === 'tasks'">
            <ReportPanelState
              v-if="!report.tasks.length"
              :title="report.task_status ? '没有符合筛选条件的任务' : '所选日期内暂无套料任务'"
              class="pc-empty-panel"
            />
            <template v-else>
              <div class="pc-tbl-scroll">
                <table class="lr-dt" aria-label="套料生产明细表">
                  <colgroup>
                    <col style="width: 52px;" />
                    <col style="width: 156px;" />
                    <col style="width: 86px;" />
                    <col />
                    <col style="width: 156px;" />
                    <col style="width: 156px;" />
                    <col style="width: 154px;" />
                    <col style="width: 74px;" />
                  </colgroup>
                  <thead>
                    <tr>
                      <th class="idx">序号</th>
                      <th>船号 / 船名</th>
                      <th>分段号</th>
                      <th>任务名</th>
                      <th>开始时间</th>
                      <th>结束时间</th>
                      <th class="num"><i class="lr-th-dot teal" />整料切割 (m)</th>
                      <th class="idx">详情</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(row, idx) in report.tasks"
                      :key="row.lot_no"
                      class="pc-task-row"
                      tabindex="0"
                      :title="`查看 ${row.lot_no} 详情`"
                      @click="selectedTask = row"
                      @keydown="handleRowKeydown($event, row)"
                    >
                      <td class="idx">{{ taskPageStart + idx + 1 }}</td>
                      <td :title="`${row.ship_no ?? ''} ${row.ship_name ?? ''}`.trim()">
                        <span v-if="row.ship_no" class="pc-code">{{ row.ship_no }}</span>
                        <span v-if="row.ship_name" class="pc-ship-name">{{ row.ship_name }}</span>
                        <span v-if="!row.ship_no && !row.ship_name" class="pc-muted">—</span>
                      </td>
                      <td class="code" :title="row.section_no || undefined">{{ row.section_no ?? '—' }}</td>
                      <td class="primary" :title="row.task_names.join('、') || undefined">{{ row.task_names.join('、') || '—' }}</td>
                      <td class="pc-muted" :title="formatChineseDateTime(row.started_at, '—')">{{ compactTime(row.started_at) }}</td>
                      <td class="pc-muted" :title="formatChineseDateTime(row.completed_at, '—')">{{ compactTime(row.completed_at) }}</td>
                      <td class="num">
                        <span v-if="row.cut_length_m != null" class="lr-bar-cell">
                          <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.cut_length_m) }" /></span>
                          <span>{{ num1.format(row.cut_length_m) }}</span>
                        </span>
                        <span v-else class="pc-muted">—</span>
                      </td>
                      <td class="idx">
                        <button type="button" class="pc-row-btn" @click.stop="selectedTask = row">查看</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="lr-pager">
                <div class="lr-pg-left">
                  <span>第 {{ taskPageStart + 1 }}–{{ Math.min(taskPageStart + report.tasks.length, report.task_total) }} 条，共 {{ report.task_total }} 条</span>
                </div>
                <div class="lr-pg-nav">
                  <button
                    type="button"
                    data-slot="lr-page"
                    class="lr-pg-btn"
                    :disabled="report.page <= 1 || loading"
                    aria-label="上一页"
                    @click="changePage(report.page - 1)"
                  >
                    ‹
                  </button>
                  <template v-for="(item, i) in visibleTaskPages" :key="`${item}-${i}`">
                    <span v-if="item === '...'" class="pc-pg-ellipsis">…</span>
                    <button
                      v-else
                      type="button"
                      data-slot="lr-page"
                      class="lr-pg-btn"
                      :class="{ active: item === report.page }"
                      :disabled="loading"
                      @click="changePage(item)"
                    >
                      {{ item }}
                    </button>
                  </template>
                  <button
                    type="button"
                    data-slot="lr-page"
                    class="lr-pg-btn"
                    :disabled="report.page >= taskTotalPages || loading"
                    aria-label="下一页"
                    @click="changePage(report.page + 1)"
                  >
                    ›
                  </button>
                </div>
              </div>
            </template>
          </div>

          <div v-show="dataTab === 'monthly'">
            <ProfileCuttingMonthly
              :active="pageActive"
              :line-id="activeLine.id"
              :today="today"
              :revision="monthlyRevision"
              embedded
              @update:count="monthlyCount = $event"
            />
          </div>
        </section>

        <!-- ④ 统一风格智能分析 -->
        <ProfileCuttingAnalysisPanel
          :active="pageActive"
          :report="report"
          :line-id="activeLine.id"
          :busy="loading"
          @refresh-report="refreshAnalysisSource"
        />
      </template>
    </template>

    <!-- 套料完整详情抽屉（保留全部 16 字段，零信息丢失） -->
    <AppSheet
      v-model="drawerOpen"
      width="min(560px, 100vw)"
      :title="selectedTask ? `套料 ${selectedTask.lot_no}` : '套料详情'"
      closable
    >
      <div v-if="selectedTask" class="pc-drawer-grid">
        <div v-for="[label, value] in drawerFields" :key="label" class="pc-dl-item">
          <span>{{ label }}</span>
          <strong>{{ value }}</strong>
        </div>
      </div>
    </AppSheet>
  </div>
</template>

<style scoped>
.pc-page {
  --pp-card: light-dark(#ffffff, #1c1c1f);
  --pp-tfoot: light-dark(#f9fafb, #222226);
  --pp-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --pp-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --pp-border: light-dark(rgb(15 23 42 / .075), rgb(255 255 255 / .08));
  --pp-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --pp-fg: light-dark(#111827, #f3f3f5);
  --pp-fg-2: light-dark(#374151, #d4d4d8);
  --pp-fg-3: light-dark(#64748b, #9ca3af);
  --pp-fg-4: light-dark(#94a3b8, #6b7280);
  --pp-teal: light-dark(#0d9488, #2dd4bf);
  --pp-teal-text: light-dark(#0f766e, #5eead4);
  --pp-sky: light-dark(#0284c7, #38bdf8);
  --pp-amber-text: light-dark(#b45309, #fbbf24);
  --pp-amber-soft: light-dark(rgb(217 119 6 / .10), rgb(245 176 65 / .14));
  --pp-btn-bg: light-dark(#111827, #f3f3f5);
  --pp-btn-fg: light-dark(#ffffff, #111827);
  --pp-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  --pp-shadow: light-dark(0 1px 2px rgb(15 23 42 / .03), 0 1px 2px rgb(0 0 0 / .28));

  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 32px;
  min-width: 0;
  font-variant-numeric: tabular-nums lining-nums;
}

.pc-hero { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.pc-hero-left { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.pc-hero h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: -0.02em; color: var(--pp-fg); }
.pc-line-chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 500; color: var(--pp-fg-3); }
.pc-line-chip i { width: 6px; height: 6px; border-radius: 99px; background: var(--pp-sky); }
.pc-query-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.pc-query-bar :deep(.drp-trigger) { height: 32px; }
.pc-btn-primary {
  appearance: none;
  border: 0;
  background: var(--pp-btn-bg);
  color: var(--pp-btn-fg);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  height: 32px;
  padding: 0 13px;
  border-radius: 8px;
  cursor: pointer;
  white-space: nowrap;
}
.pc-btn-primary:hover:not(:disabled) { opacity: 0.9; }
.pc-btn-primary:disabled { opacity: 0.55; cursor: not-allowed; }
.pc-dirty-note { padding: 8px 14px; border-radius: 10px; font-size: 12.5px; background: var(--pp-amber-soft); color: var(--pp-amber-text); }

.pc-card {
  background: var(--pp-card);
  border: 1px solid var(--pp-border);
  border-radius: 14px;
  box-shadow: var(--pp-shadow);
  overflow: hidden;
  min-width: 0;
}
.pc-card-hd {
  padding: 12px 20px;
  border-bottom: 1px solid var(--pp-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.pc-hd-title { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.pc-card-hd h2 { margin: 0; font-size: 14.5px; font-weight: 650; letter-spacing: -0.01em; color: var(--pp-fg); }
.pc-hd-meta { font-size: 12px; color: var(--pp-fg-3); }
.pc-warn-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 550;
  background: var(--pp-amber-soft);
  color: var(--pp-amber-text);
}

/* ① 四大核心 KPI */
.pc-kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-bottom: 1px solid var(--pp-border);
}
.pc-kpi-cell { position: relative; padding: 16px 20px 14px; display: grid; gap: 5px; min-width: 0; }
.pc-kpi-cell + .pc-kpi-cell { border-left: 1px solid var(--pp-border); }
.pc-kpi-cell.is-primary::before {
  content: '';
  position: absolute;
  top: 0;
  left: 20px;
  right: 20px;
  height: 2px;
  background: var(--pp-teal);
  border-radius: 0 0 2px 2px;
}
.pc-kpi-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; font-weight: 500; color: var(--pp-fg-3); }
.pc-kpi-val { display: flex; align-items: baseline; gap: 5px; line-height: 1.1; }
.pc-kpi-val strong { font-size: 26px; font-weight: 700; color: var(--pp-fg); letter-spacing: -0.025em; white-space: nowrap; }
.pc-kpi-cell.is-teal .pc-kpi-val strong { color: var(--pp-teal-text); }
.pc-kpi-val small { font-size: 13px; font-weight: 500; color: var(--pp-fg-3); }
.pc-kpi-foot { font-size: 11.5px; color: var(--pp-fg-4); }

/* ② 双栏趋势图 */
.pc-charts-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }

/* ③ 单卡双 Tab 控制台 */
.pc-console-hd {
  padding: 0 18px;
  min-height: 48px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--pp-border);
}
.pc-tabs { display: flex; align-items: stretch; gap: 20px; height: 48px; }
.pc-tab {
  appearance: none;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  padding: 0 2px;
  font: inherit;
  font-size: 13.5px;
  font-weight: 550;
  color: var(--pp-fg-3);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.pc-tab:hover { color: var(--pp-fg); }
.pc-tab.active { color: var(--pp-fg); font-weight: 650; border-bottom-color: var(--pp-fg); }
.pc-tab-cnt {
  font-size: 11.5px;
  font-weight: 550;
  color: var(--pp-fg-3);
  background: var(--pp-tfoot);
  border: 1px solid var(--pp-border);
  padding: 0 6px;
  border-radius: 99px;
  height: 18px;
  display: inline-flex;
  align-items: center;
}
.pc-filter-pills { display: inline-flex; align-items: center; gap: 4px; }
.pc-fpill {
  appearance: none;
  height: 26px;
  padding: 0 9px;
  border-radius: 99px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--pp-fg-3);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.pc-fpill:hover:not(:disabled) { background: var(--pp-slot); color: var(--pp-fg); }
.pc-fpill.active { background: var(--pp-tfoot); border-color: var(--pp-border); color: var(--pp-fg); font-weight: 600; }
.pc-fpill-cnt { margin-left: 4px; color: var(--pp-amber-text); font-weight: 600; }
.pc-empty-panel { border: 0; margin: 0; }

.pc-tbl-scroll { overflow-x: auto; scrollbar-width: thin; scrollbar-color: transparent transparent; }
.pc-card:hover .pc-tbl-scroll { scrollbar-color: var(--pp-scroll) transparent; }
.pc-tbl-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.pc-tbl-scroll::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.pc-card:hover .pc-tbl-scroll::-webkit-scrollbar-thumb { background: var(--pp-scroll); }

.lr-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.lr-dt thead th {
  padding: 10px 12px;
  border-bottom: 1px solid var(--pp-border);
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--pp-fg-2);
  white-space: nowrap;
  background: var(--pp-tfoot);
}
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 10px; padding-right: 10px; color: var(--pp-fg-3); }
.lr-dt tbody td {
  height: 44px;
  padding: 0 12px;
  border-bottom: 1px solid var(--pp-border);
  color: var(--pp-fg-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.pc-task-row { cursor: pointer; }
.pc-task-row:hover td { background: var(--pp-hover); }
.pc-task-row:focus-visible { outline: 2px solid var(--pp-teal); outline-offset: -2px; }
.lr-dt td.primary { color: var(--pp-fg); font-weight: 600; }
.lr-dt td.code, .pc-code { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12px; color: var(--pp-fg); }
.pc-ship-name { margin-left: 6px; color: var(--pp-fg-3); font-size: 12.5px; }
.pc-muted { color: var(--pp-fg-3); }
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--pp-teal); }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 48px; text-align: right; color: var(--pp-fg); font-weight: 600; }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--pp-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; background: var(--pp-teal); }
.pc-row-btn {
  appearance: none;
  border: 1px solid var(--pp-border-strong);
  background: var(--pp-card);
  color: var(--pp-fg-2);
  font: inherit;
  font-size: 12px;
  height: 26px;
  padding: 0 10px;
  border-radius: 6px;
  cursor: pointer;
}
.pc-row-btn:hover { background: var(--pp-hover); color: var(--pp-fg); }

.lr-pager { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 18px; border-top: 1px solid var(--pp-border); font-size: 12px; color: var(--pp-fg-3); }
.lr-pg-left { white-space: nowrap; }
.lr-pg-nav { display: flex; align-items: center; gap: 3px; }
.lr-pg-btn { appearance: none; border: 1px solid transparent; background: transparent; color: var(--pp-fg-2); font: inherit; font-size: 12px; min-width: 26px; height: 26px; padding: 0 6px; border-radius: 6px; cursor: pointer; }
.lr-pg-btn:hover:not(:disabled) { background: var(--pp-hover); color: var(--pp-fg); }
.lr-pg-btn.active { background: var(--pp-slot); border-color: var(--pp-border); color: var(--pp-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.pc-pg-ellipsis { padding: 0 4px; color: var(--pp-fg-3); }

/* 抽屉 16 字段详情 */
.pc-drawer-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; }
.pc-dl-item { padding-bottom: 10px; border-bottom: 1px solid var(--pp-border); display: grid; gap: 3px; }
.pc-dl-item span { font-size: 11.5px; color: var(--pp-fg-3); }
.pc-dl-item strong { font-size: 13px; font-weight: 600; color: var(--pp-fg); overflow-wrap: anywhere; }

@media (max-width: 1120px) {
  .pc-kpi-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .pc-kpi-cell:nth-child(3) { border-left: 0; border-top: 1px solid var(--pp-border); }
  .pc-kpi-cell:nth-child(4) { border-top: 1px solid var(--pp-border); }
  .pc-charts-grid { grid-template-columns: 1fr; }
}
</style>
