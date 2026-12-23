<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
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
watch(() => activeLine.value?.id, () => { report.value = null })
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

function compactTime(value: string | null) {
  if (!value) return '—'
  const clean = value.replace('T', ' ')
  return clean.length >= 16 ? clean.slice(0, 16) : clean
}

function taskStatusLabel(row: ProfileTask) {
  if (row.status === 'exception') return row.needs_review ? '待核对' : '异常'
  return row.carried ? '结转在制' : statusLabels[row.status]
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
        <button type="button" data-slot="pc-submit" class="pc-btn-primary" :disabled="loading" @click="submit">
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
          <div class="rs-tab-bar">
            <div class="rs-tabs" role="tablist" aria-label="报表明细与月度统计">
              <button
                type="button"
                role="tab"
                data-slot="pc-tab"
                :aria-selected="dataTab === 'tasks'"
                @click="dataTab = 'tasks'"
              >
                套料生产明细 <span class="rs-tab-count">{{ report.task_total }}</span>
              </button>
              <button
                type="button"
                role="tab"
                data-slot="pc-tab"
                :aria-selected="dataTab === 'monthly'"
                @click="dataTab = 'monthly'"
              >
                近 12 个月生产统计 <span v-if="monthlyCount" class="rs-tab-count">{{ monthlyCount }}</span>
              </button>
            </div>

            <div v-if="dataTab === 'tasks'" class="pc-filter-pills" role="group" aria-label="任务状态">
              <button
                type="button"
                data-slot="pc-filter"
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
                data-slot="pc-filter"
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
              <div class="rs-tbl-scroll">
                <table class="lr-dt" aria-label="套料生产明细表">
                  <thead>
                    <tr>
                      <th class="idx">序号</th>
                      <th>船号</th>
                      <th>船名</th>
                      <th>分段号</th>
                      <th>任务名</th>
                      <th>状态</th>
                      <th class="num"><i class="lr-th-dot teal" />整料切割 (m)</th>
                      <th class="num">本期完工</th>
                      <th class="num">完成率</th>
                      <th>开始时间</th>
                      <th>结束时间</th>
                      <th>套料号</th>
                      <th class="num">总件数</th>
                      <th class="num">累计完工</th>
                      <th class="num">剩余件数</th>
                      <th class="num">开孔数</th>
                      <th>最近任务记录</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, idx) in report.tasks" :key="row.lot_no">
                      <td class="idx">{{ taskPageStart + idx + 1 }}</td>
                      <td :title="row.ship_no || undefined"><span class="table-text">{{ row.ship_no || '—' }}</span></td>
                      <td :title="row.ship_name || undefined"><span class="table-text">{{ row.ship_name || '—' }}</span></td>
                      <td :title="row.section_no || undefined"><span class="table-text">{{ row.section_no ?? '—' }}</span></td>
                      <td class="primary" :title="row.task_names.join('、') || undefined"><span class="table-text">{{ row.task_names.join('、') || '—' }}</span></td>
                      <td>{{ taskStatusLabel(row) }}</td>
                      <td class="num">
                        <span v-if="row.cut_length_m != null">{{ num1.format(row.cut_length_m) }}</span>
                        <span v-else class="pc-muted">—</span>
                      </td>
                      <td class="num">{{ row.period_parts }}</td>
                      <td class="num">{{ row.completion_percent == null ? '—' : row.completion_percent.toFixed(1) + '%' }}</td>
                      <td class="pc-muted" :title="formatChineseDateTime(row.started_at, '—')">{{ compactTime(row.started_at) }}</td>
                      <td class="pc-muted" :title="formatChineseDateTime(row.completed_at, '—')">{{ compactTime(row.completed_at) }}</td>
                      <td :title="row.lot_no"><span class="table-text">{{ row.lot_no }}</span></td>
                      <td class="num">{{ row.part_count ?? '—' }}</td>
                      <td class="num">{{ row.completed_parts ?? '—' }}</td>
                      <td class="num">{{ row.remaining_parts ?? '—' }}</td>
                      <td class="num">{{ row.hole_count ?? '—' }}</td>
                      <td class="pc-muted" :title="formatChineseDateTime(row.last_seen, '—')">{{ compactTime(row.last_seen) }}</td>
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
                    <span v-if="item === '...'" class="lr-pg-ellipsis">…</span>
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
  </div>
</template>

<style scoped src="../assets/production-output.css"></style>
<style scoped>
/* ③ 单卡双 Tab 控制台 */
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

.pc-muted { color: var(--pp-fg-3); }
</style>
