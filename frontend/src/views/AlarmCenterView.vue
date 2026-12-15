<script setup lang="ts">
import { NCollapse, NCollapseItem, NPopconfirm, NSwitch, NTag } from 'naive-ui'
import AppReportTable from '../components/AppReportTable.vue'
import type { AlarmIncident, AlarmIncidentSummary, AlarmReport } from '../types/alarms'

import { toError } from '../utils/errors'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { alarmPageSize, readAlarmCenter, type CenterReport } from '../api/alarmCenter'
import { deleteAlarmReport, getAlarmReportConfiguration, saveAlarmReportConfiguration } from '../api/alarms'
import heroImage from '../assets/home-laser-cutting.webp'
import AppIcon from '../components/AppIcon.vue'
import { alarmConfidencePercent, latestModelAlarmReport } from '../utils/alarmAnalysis.ts'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'

const monitors = ref<Awaited<ReturnType<typeof readAlarmCenter>>['monitors']>([])
const failedMachines = computed(() => monitors.value.filter(m => !m.status).map(m => formatDeviceDisplay(m.machine.name)))
const incidents = ref<AlarmIncident[]>([])
const reports = ref<AlarmReport[]>([])
const reportItems = ref<CenterReport[]>([])
const deletingReport = ref(false)
const deleteError = ref('')
const reportSection = ref<HTMLElement | null>(null)
const reading = ref(false)
const loading = computed(() => reading.value || deletingReport.value)
const error = ref('')
const reportEnabled = ref<boolean | null>(null)
const reportConfigBusy = ref(false)
const reportConfigError = ref('')
const activeSeverity = ref('all')
const onlyOpen = ref(false)
const incidentPage = ref(1)
const reportPage = ref(1)
const reportSummary = ref({ total: 0, completed_count: 0, page_count: 1 })
const incidentSummary = ref<Omit<AlarmIncidentSummary, 'dominant_alarm'>>({
  total: 0,
  all_total: 0,
  open_count: 0,
  page_count: 1,
  severity_counts: { critical: 0, high: 0, warning: 0 },
})
const currentTime = ref(new Date())
let refreshTimer: number | null = null
let clockTimer: number | null = null
let requestController: AbortController | null = null
let requestSequence = 0
let pageActive = false
const isPageActive = () => pageActive

const openCount = computed(() => incidentSummary.value.open_count || 0)
const completedCount = computed(() => reportSummary.value.completed_count || 0)
const severityLabels: Record<string, string> = { warning: '提示', high: '一般', critical: '严重' }
const reportStatusLabels: Record<string, string> = { generating: '生成中', completed: '已生成', failed: '生成失败' }
const severityTabs = computed(() => [
  { value: 'all', label: '全部', count: incidentSummary.value.all_total || 0 },
  { value: 'critical', label: '严重', count: incidentSummary.value.severity_counts.critical || 0 },
  { value: 'high', label: '一般', count: incidentSummary.value.severity_counts.high || 0 },
  { value: 'warning', label: '提示', count: incidentSummary.value.severity_counts.warning || 0 },
])

const filteredIncidents = computed(() => incidents.value.map((item) => ({
  ...item,
  reportDisplay: incidentReportDisplay(item),
})))
const incidentPageCount = computed(() => incidentSummary.value.page_count || 1)
const reportPageCount = computed(() => reportSummary.value.page_count || 1)
const latestAiReport = computed(() => latestModelAlarmReport(reports.value))
const latestAiAnalysis = computed(() => latestAiReport.value?.analysis || null)
const analysisCounts = computed(() => {
  const facts = latestAiAnalysis.value?.facts ?? []
  return [
    { title: '关联告警', icon: 'bell', count: facts.length, tone: 'info' },
    ...['critical', 'high', 'warning'].map(severity => ({
      title: severityLabels[severity], icon: 'alert',
      count: facts.filter(fact => fact.severity === severity).length,
      tone: severity === 'critical' ? 'error' : 'warning',
    })),
  ]
})
const analysisColumns = [
  { key: 'id', title: '证据', align: 'left' },
  { key: 'c1', title: '告警', align: 'left' },
  { key: 'c2', title: '设备', align: 'left' },
  { key: 'c3', title: '级别', align: 'center' },
  { key: 'c4', title: '开始时间', align: 'left' },
  { key: 'c5', title: '状态', align: 'center' },
] as const

function formatBytes(value: number | null | undefined) {
  if (!value) return '--'
  return value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(value / 1024)} KB`
}

function durationLabel(item: AlarmIncident) {
  const startValue = item.first_start_time
  if (!startValue) return '--'
  const start = new Date(startValue).getTime()
  const endValue = item.status === 'closed' ? item.latest_remove_time : currentTime.value
  if (!endValue) return '--'
  const end = endValue instanceof Date ? endValue.getTime() : new Date(endValue).getTime()
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '--'
  const minutes = Math.max(0, Math.floor((end - start) / 60_000))
  if (minutes < 60) return `${minutes || 1} 分钟`
  const hours = Math.floor(minutes / 60)
  const remain = minutes % 60
  return hours < 24 ? `${hours} 小时 ${remain} 分钟` : `${Math.floor(hours / 24)} 天 ${hours % 24} 小时`
}

function possibleCause(item: AlarmIncident) {
  return item.alarm_class || item.alarm_desc || '等待进一步分析'
}

function reportName(item: AlarmReport) {
  return formatDeviceDisplay(item.pdf_filename || `${item.machine_no || '设备'}_告警报告_${String(item.created_at || '').slice(0, 10).replaceAll('-', '')}`)
}

function incidentReportDisplay(item: AlarmIncident) {
  if (!item.pdf_report_id && reportEnabled.value === false) {
    return { label: '已暂停', title: '恢复自动生成后将补生成报告', state: 'paused' }
  }
  if (!item.pdf_report_id) return { label: '待生成', title: '尚未关联报告，等待系统生成', state: 'pending' }
  if (!item.report_status) return { label: '报告不存在', title: '关联的报告记录不存在', state: 'unavailable' }
  if (item.report_status === 'completed') {
    return item.report_view_url
      ? { label: '查看', url: item.report_view_url, title: '查看已生成的告警报告', state: 'completed' }
      : { label: '报告不可用', title: '报告记录已完成，但尚无可用的查看文件', state: 'unavailable' }
  }
  return {
    label: reportStatusLabels[item.report_status] || '状态未知',
    title: item.report_error_message || (item.report_status === 'generating' ? '报告正在生成，完成后可查看' : '请查看下方实体告警报告记录'),
    state: item.report_status,
  }
}

function evidenceLabel(ids: unknown) {
  return (Array.isArray(ids) ? ids : []).map((id) => `[${id}]`).join('、') || '未提供'
}

function priorityLabel(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number) ? `优先级 ${number}` : '建议措施'
}


async function selectSeverity(value: string) {
  if (loading.value || activeSeverity.value === value) return
  activeSeverity.value = value
  incidentPage.value = 1
  incidents.value = []
  await loadData()
}

async function toggleOpenFilter() {
  if (loading.value) return
  onlyOpen.value = !onlyOpen.value
  incidentPage.value = 1
  incidents.value = []
  await loadData()
}

async function changeIncidentPage(value: number) {
  if (loading.value || value < 1 || value > incidentPageCount.value) return
  await loadData({ incidentPage: value })
}

async function changeReportPage(value: number) {
  if (loading.value || value < 1 || value > reportPageCount.value) return
  await loadData({ reportPage: value })
}

function stopRefreshTimer() {
  if (!refreshTimer) return
  window.clearTimeout(refreshTimer)
  refreshTimer = null
}

function scheduleRefresh() {
  stopRefreshTimer()
  if (!isPageActive()) return
  refreshTimer = window.setTimeout(async () => {
    refreshTimer = null
    await loadData()
    scheduleRefresh()
  }, 60_000)
}

async function loadReportConfiguration(signal: AbortSignal) {
  if (reportConfigBusy.value) return
  reportConfigBusy.value = true
  reportConfigError.value = ''
  try {
    reportEnabled.value = (await getAlarmReportConfiguration(signal)).enabled
  } catch {
    if (!signal.aborted) {
      reportEnabled.value = null
      reportConfigError.value = '开关读取失败，请刷新重试'
    }
  } finally {
    reportConfigBusy.value = false
  }
}

async function toggleReportGeneration(enabled: boolean) {
  if (reportConfigBusy.value || reportEnabled.value === null) return
  reportConfigBusy.value = true
  reportConfigError.value = ''
  try {
    reportEnabled.value = (await saveAlarmReportConfiguration({ enabled })).enabled
  } catch (caught) {
    reportConfigError.value = '开关保存失败，' + toError(caught).message
  } finally {
    reportConfigBusy.value = false
  }
}

async function removeReport(item: CenterReport) {
  if (loading.value) return false
  deletingReport.value = true
  deleteError.value = ''
  try {
    await deleteAlarmReport(item.report_id, item.deviceId)
  } catch (caught) {
    deleteError.value = toError(caught).message
    return false
  } finally {
    deletingReport.value = false
  }
  await loadData()
  await nextTick()
  reportSection.value?.querySelector<HTMLElement>('button:not([disabled]), [role="switch"][tabindex="0"]')?.focus()
  return true
}

async function loadData({ incidentPage: targetIncidentPage = incidentPage.value, reportPage: targetReportPage = reportPage.value }: { incidentPage?: number; reportPage?: number } = {}) {
  if (!isPageActive() || requestController || deletingReport.value) return
  const controller = new AbortController()
  const sequence = ++requestSequence
  requestController = controller
  reading.value = true
  const configuration = loadReportConfiguration(controller.signal)
  error.value = ''
  deleteError.value = ''
  try {
    const data = await readAlarmCenter({
      status: onlyOpen.value ? 'open' : '',
      severity: activeSeverity.value === 'all' ? '' : activeSeverity.value,
    }, targetIncidentPage, targetReportPage, controller.signal)
    if (!isPageActive() || controller.signal.aborted || sequence !== requestSequence) return
    monitors.value = data.monitors
    incidents.value = data.incidents.items
    incidentPage.value = data.incidents.page
    incidentSummary.value = data.incidents
    reports.value = data.recent
    reportItems.value = data.reports.items
    reportPage.value = data.reports.page
    reportSummary.value = data.reports
    currentTime.value = new Date()
  } catch (caught) {
    const exception = toError(caught)
    if (exception.name !== 'AbortError' && isPageActive() && sequence === requestSequence) {
      error.value = exception.message
    }
  } finally {
    await configuration
    if (sequence === requestSequence) {
      requestController = null
      reading.value = false
    }
  }
}

onMounted(async () => {
  pageActive = true
  await loadData()
  if (!isPageActive()) return
  scheduleRefresh()
  clockTimer = window.setInterval(() => { currentTime.value = new Date() }, 30_000)
})
onBeforeUnmount(() => {
  pageActive = false
  stopRefreshTimer()
  window.clearInterval(clockTimer ?? undefined)
  clockTimer = null
  requestSequence += 1
  requestController?.abort()
  requestController = null
  reading.value = false
})

const incidentTableColumns = [
  { key: 'c0', title: "告警级别", width: 88, align: 'center', fixed: 'left' },
  { key: 'c1', title: "设备名称", width: 120, align: 'left' },
  { key: 'c2', title: "异常类型", minWidth: 160, align: 'left' },
  { key: 'c3', title: "告警时间", width: 184, align: 'left' },
  { key: 'c4', title: "发现时间", width: 184, align: 'left' },
  { key: 'c5', title: "持续时长", width: 96, align: 'right' },
  { key: 'c6', title: "当前状态", width: 88, align: 'center' },
  { key: 'c7', title: "可能原因", minWidth: 200, align: 'left' },
  { key: 'c8', title: "处理状态", width: 96, align: 'center' },
  { key: 'c9', title: "操作", width: 104, align: 'center', fixed: 'right', ellipsis: false }
] as const

const reportTableColumns = [
  { key: 'c0', title: "报告名称", minWidth: 240, align: 'left', fixed: 'left' },
  { key: 'c6', title: "设备名称", width: 120, align: 'left' },
  { key: 'c1', title: "关联事件", width: 180, align: 'left' },
  { key: 'c2', title: "生成时间", width: 184, align: 'left' },
  { key: 'c3', title: "文件大小", width: 104, align: 'right' },
  { key: 'c4', title: "状态", width: 104, align: 'center' },
  { key: 'c5', title: "操作", width: 180, align: 'center', fixed: 'right', ellipsis: false }
] as const
</script>

<template>
  <div class="alarm-page">
    <section class="page-hero report-hero alarm-hero" :style="{ '--alarm-hero-image': `url(${heroImage})` }">
      <div class="alarm-hero__copy">
        <h1>智能告警中心</h1>
        <NButton text type="primary" @click="reportSection?.focus()">查看实体告警报告</NButton>
      </div>
      <div v-if="!monitors.length && !error" role="status">正在读取监控状态</div>
      <div v-else-if="monitors.length" class="alarm-monitors">
        <div v-for="{ machine, status, error: reason } in monitors" :key="machine.id" class="monitor-card" :class="{ ready: status?.enabled && status.worker_running }">
          <div class="monitor-card__head">
            <span class="monitor-pulse"><AppIcon :name="status?.enabled && status.worker_running ? 'check' : 'alert'" size="17" /></span>
            <p><small>{{ formatDeviceDisplay(machine.name) }}</small><strong role="status">{{ !status ? '状态未知' : status.enabled ? (status.worker_running ? '运行中' : '等待启动') : '未启用' }}</strong></p>
          </div>
          <dl v-if="status">
            <div><dt>统计起点</dt><dd>{{ formatChineseDateTime(status.monitor_start_at) }}</dd></div>
            <div><dt>最近检测</dt><dd>{{ formatChineseDateTime(status.last_success_at) }}</dd></div>
            <div><dt title="ALARM_INFO_ID">同步游标</dt><dd>{{ status.last_alarm_id }}</dd></div>
          </dl>
          <p v-else>{{ reason }}</p>
        </div>
      </div>
    </section>

    <div v-if="error" class="global-error" role="alert"><strong>告警数据读取失败</strong><span>{{ error }}{{ monitors.length ? '；当前显示上次成功读取的数据。' : '；当前告警状态未知。' }}</span><NButton @click="loadData()">重试</NButton></div>
    <div v-else-if="failedMachines.length" class="alarm-notice" role="alert">{{ failedMachines.join('、') }} 读取失败，以下统计和列表仅包含读取成功的设备。<NButton @click="loadData()">重试</NButton></div>
    <div v-if="monitors.some(m => m.status && !m.status.enabled)" class="alarm-notice"><AppIcon name="alert" size="18" />部分设备监控未启用，请检查部署配置。</div>

    <section v-if="monitors.length" class="leadership-kpis alarm-kpis" aria-label="告警监控概况">
      <article class="alarm-kpi kpi-sky">
        <span class="alarm-kpi__icon"><AppIcon name="factory" size="22" tone="muted" /></span>
        <div><span>监控设备</span><p><strong>{{ monitors.length - failedMachines.length }}</strong> 台</p></div>
      </article>
      <article class="alarm-kpi kpi-red">
        <span class="alarm-kpi__icon"><AppIcon name="alert" size="22" /></span>
        <div><span>未解除告警</span><p><strong>{{ openCount }}</strong> 项</p></div>
      </article>
      <article class="alarm-kpi kpi-indigo">
        <span class="alarm-kpi__icon"><AppIcon name="database" size="22" tone="muted" /></span>
        <div><span>告警总数</span><p><strong>{{ incidentSummary.all_total }}</strong> 项</p></div>
      </article>
      <article class="alarm-kpi kpi-green">
        <span class="alarm-kpi__icon"><AppIcon name="file" size="22" tone="muted" /></span>
        <div><span>已生成报告</span><p><strong>{{ completedCount }}</strong> 份</p></div>
      </article>
    </section>

    <div class="alarm-content-grid">
      <section class="panel alarm-list">
        <div class="alarm-section-head">
          <div class="alarm-section-title"><span class="section-icon danger"><AppIcon name="bell" size="18" /></span><h2>告警事件</h2></div>
          <NRadioGroup class="alarm-tabs" name="alarm-severity" :value="activeSeverity" :disabled="loading" role="radiogroup" aria-label="按告警级别筛选" @update:value="selectSeverity($event as string)">
            <NRadioButton v-for="tab in severityTabs" :key="tab.value" :value="tab.value">{{ tab.label }}（{{ tab.count }}）</NRadioButton>
          </NRadioGroup>
          <NButton class="alarm-status-filter" :class="{ active: onlyOpen }" attr-type="button" :aria-pressed="onlyOpen" :disabled="loading" @click="toggleOpenFilter"><AppIcon name="alert" size="14" />当前异常（{{ openCount }}）</NButton>
          <NButton class="alarm-refresh-button" attr-type="button" :disabled="loading" :aria-busy="loading" @click="loadData()" :loading="loading">
            <AppIcon v-if="!loading" name="activity" size="15" />{{ loading ? '刷新中' : '刷新数据' }}
          </NButton>
        </div>
        <div v-if="loading && !incidents.length" class="alarm-empty-state" role="status">
          <span class="spinner dark" aria-hidden="true"></span><strong>正在读取告警事件</strong>
        </div>
        <div v-else-if="error && !incidents.length" class="alarm-empty-state" role="status"><strong>告警事件读取失败</strong><span>当前告警状态未知，请重试读取。</span></div>
        <div v-else-if="!filteredIncidents.length" class="alarm-empty-state" role="status">
          <span class="empty-icon"><AppIcon name="check" size="24" /></span><strong>当前筛选下暂无告警</strong><span>{{ onlyOpen ? '当前没有状态异常的告警。' : activeSeverity === 'all' ? '暂无告警记录。' : '当前级别暂无告警。' }}监控服务状态见页头。</span>
        </div>
        <div v-else class="alarm-table-wrap">
          <AppReportTable :columns="incidentTableColumns" :items="filteredIncidents" :total="incidentSummary.total" :page="incidentPage" :page-size="alarmPageSize" :max-height="null" @page="changeIncidentPage" :row-key="item => item.incident_id" aria-label="切割机告警事件" :loading="loading">
        <template #c0="{ row: item }"><NTag class="severity-badge" :class="item.severity" size="small" :type="item.severity === 'critical' ? 'error' : item.severity === 'high' ? 'warning' : 'info'">{{ severityLabels[item.severity] || item.severity }}</NTag></template>
        <template #c1="{ row: item }">{{ formatDeviceDisplay(item.machine_no) || '--' }}</template>
        <template #c2="{ row: item }"><strong class="alarm-name">{{ item.alarm_desc || '--' }}</strong><small>{{ item.alarm_code || item.alarm_type || '--' }}</small></template>
        <template #c3="{ row: item }">{{ formatChineseDateTime(item.first_start_time) }}</template>
        <template #c4="{ row: item }">{{ formatChineseDateTime(item.first_seen_at) }}</template>
        <template #c5="{ row: item }">{{ durationLabel(item) }}</template>
        <template #c6="{ row: item }"><NTag class="live-state" :class="item.status" size="small" :type="item.status === 'open' ? 'error' : 'success'">{{ item.status === 'open' ? '异常' : '正常' }}</NTag></template>
        <template #c7="{ row: item }"><div class="cause-cell">{{ possibleCause(item) }}</div></template>
        <template #c8="{ row: item }"><NTag class="incident-state" :class="item.status" size="small" :type="item.status === 'open' ? 'warning' : 'success'">{{ item.status === 'open' ? '待处理' : '已处理' }}</NTag></template>
        <template #c9="{ row: item }"><div class="report-actions"><a v-if="item.reportDisplay.url" :href="item.reportDisplay.url" :title="item.reportDisplay.title" target="_blank" rel="noopener">{{ item.reportDisplay.label }}</a><span v-else class="report-status" :class="item.reportDisplay.state" :title="item.reportDisplay.title">{{ item.reportDisplay.label }}</span></div></template>
      </AppReportTable>
        </div>

      </section>

      <aside class="alarm-insights alarm-ai-panel" aria-labelledby="alarm-insights-title">
        <header>
          <div class="alarm-section-title"><span class="section-icon"><AppIcon name="sparkles" size="18" /></span><h2 id="alarm-insights-title">AI 告警分析</h2></div>
          <span v-if="latestAiReport">{{ formatDeviceDisplay(latestAiReport.machine_no) }} · {{ formatChineseDateTime(latestAiReport.completed_at || latestAiReport.created_at) }}</span>
        </header>
        <div v-if="loading && !reports.length" class="alarm-ai-empty" role="status"><span class="spinner dark" aria-hidden="true"></span><strong>正在读取模型分析</strong></div>
        <div v-else-if="error && !reports.length" class="alarm-ai-empty" role="status"><strong>模型分析读取失败</strong><span>请重试读取。</span></div>
        <template v-else-if="latestAiAnalysis">
          <div class="alarm-ai-summary">
            <div><span class="alarm-ai-risk" :class="latestAiAnalysis.overall_risk">{{ severityLabels[latestAiAnalysis.overall_risk] || latestAiAnalysis.overall_risk }}</span><strong>最新模型结论</strong></div>
            <p>{{ formatDeviceDisplay(latestAiAnalysis.summary) }}</p>
            <a v-if="latestAiReport?.view_url" :href="latestAiReport.view_url" target="_blank" rel="noopener">查看完整报告</a>
          </div>
          <dl class="alarm-ai-metrics" aria-label="关联告警指标">
            <div v-for="metric in analysisCounts" :key="metric.title" class="alarm-ai-metric" :class="`alarm-ai-metric--${metric.tone}`">
              <span><AppIcon :name="metric.icon" size="21" tone="current" /></span>
              <dt>{{ metric.title }}</dt><dd>{{ metric.count }}<small> 条</small></dd>
            </div>
          </dl>

          <div v-if="latestAiAnalysis.findings.length || latestAiAnalysis.actions.length" class="alarm-ai-columns">
            <section v-if="latestAiAnalysis.findings.length" class="alarm-ai-section" aria-labelledby="alarm-ai-findings-title">
              <h3 id="alarm-ai-findings-title">关键发现</h3>
              <article v-for="(finding, index) in latestAiAnalysis.findings" :key="`${finding.title}-${index}`" class="alarm-ai-finding" :class="finding.severity">
                <header><strong>{{ formatDeviceDisplay(finding.title) }}</strong><span v-if="alarmConfidencePercent(finding.confidence) !== null">置信度 {{ alarmConfidencePercent(finding.confidence) }}%</span></header>
                <p>{{ formatDeviceDisplay(finding.analysis) }}</p>
                <p v-if="finding.possible_causes?.length" class="alarm-ai-causes"><strong>可能原因</strong>{{ formatDeviceDisplay(finding.possible_causes.join('；')) }}</p>
                <small>依据 {{ evidenceLabel(finding.evidence_ids) }}</small>
              </article>
            </section>

            <section v-if="latestAiAnalysis.actions.length" class="alarm-ai-section alarm-ai-actions" aria-labelledby="alarm-ai-actions-title">
              <h3 id="alarm-ai-actions-title">建议跟进</h3>
              <ol><li v-for="(action, index) in latestAiAnalysis.actions" :key="`${action.priority}-${index}`"><span>{{ priorityLabel(action.priority) }}</span><p>{{ formatDeviceDisplay(action.action) }}</p><small>依据 {{ evidenceLabel(action.evidence_ids) }}</small></li></ol>
            </section>
          </div>

          <NCollapse v-if="latestAiAnalysis.facts.length" class="alarm-ai-evidence" :default-expanded-names="['evidence']"><NCollapseItem name="evidence"><template #header>分析依据 / 关联告警（{{ latestAiAnalysis.facts.length }} 条）</template>
            <AppReportTable :columns="analysisColumns" :items="latestAiAnalysis.facts" :row-key="fact => fact.id" :paginate="false" aria-label="告警分析依据">
              <template #c1="{ row }">{{ formatDeviceDisplay(row.alarm_desc || row.alarm_class) }} · {{ row.alarm_code || '无编码' }}</template>
              <template #c2="{ row }">{{ formatDeviceDisplay(row.machine_no) }}</template>
              <template #c3="{ row }">{{ severityLabels[row.severity] || row.severity }}</template>
              <template #c4="{ row }">{{ formatChineseDateTime(row.start_time) }}</template>
              <template #c5="{ row }">{{ row.status === 'open' ? '未解除' : '已解除' }}</template>
            </AppReportTable>
          </NCollapseItem></NCollapse>

          <section v-if="latestAiAnalysis.limitations.length" class="alarm-ai-limitations" aria-labelledby="alarm-ai-limitations-title">
            <h3 id="alarm-ai-limitations-title">分析边界</h3>
            <ul><li v-for="item in latestAiAnalysis.limitations" :key="item">{{ formatDeviceDisplay(item) }}</li></ul>
          </section>
          <p class="alarm-ai-disclaimer">模型结论仅用于辅助排查，安全处置以现场规程和授权人员判断为准。</p>
        </template>
        <div v-else class="alarm-ai-empty" role="status"><span class="empty-icon"><AppIcon name="sparkles" size="22" /></span><strong>暂无可展示的模型分析</strong><span>{{ reports.some((item) => item.status === 'generating') ? '新的告警报告正在生成，完成后会在这里展示。' : reportEnabled === false ? '自动生成已暂停，暂无新的模型分析。' : '发现新告警并成功生成智能报告后，会在这里展示结论、证据和置信度。' }}</span></div>
      </aside>
    </div>

    <section ref="reportSection" tabindex="-1" aria-label="实体告警报告" class="panel alarm-list">
      <div class="alarm-section-head report-head">
        <div class="alarm-section-title"><span class="section-icon"><AppIcon name="file" size="18" /></span><h2>实体告警报告</h2>
          <span class="report-count">共 {{ reportSummary.total }} 份</span>
        </div>
        <div class="report-toggle">
          <span v-if="reportConfigError" role="alert">{{ reportConfigError }}</span>
          <span v-else-if="reportEnabled === false" role="status">告警仍在采集，开启后将补生成待处理报告</span>
          <span>所有切割机自动生成</span>
          <NSwitch aria-label="自动生成所有切割机的实体告警报告" :value="reportEnabled === true"
            :disabled="reportConfigBusy || reportEnabled === null" :loading="reportConfigBusy"
            @update:value="toggleReportGeneration" />
        </div>
      </div>
      <div v-if="deleteError" class="global-error" role="alert">删除报告失败，{{ deleteError }}</div>
      <div v-if="loading && !reportItems.length" class="alarm-empty-state" role="status">
        <span class="spinner dark" aria-hidden="true"></span><strong>正在读取实体告警报告</strong>
      </div>
      <div v-else-if="error && !reportItems.length" class="alarm-empty-state" role="status"><strong>告警报告读取失败</strong><span>请重试读取。</span></div>
      <div v-else-if="!reportItems.length" class="alarm-empty-state" role="status">
        <span class="empty-icon"><AppIcon name="file" size="24" /></span><strong>暂无实体告警报告</strong><span v-if="reportEnabled">发现新的告警问题后，系统将在这里生成对应的 PDF 报告。</span>
      </div>
      <div v-else class="alarm-table-wrap report-table-wrap">
        <AppReportTable :columns="reportTableColumns" :items="reportItems" :total="reportSummary.total" :page="reportPage" :page-size="alarmPageSize" @page="changeReportPage" :row-key="item => item.report_id" aria-label="实体告警报告" :loading="loading">
        <template #c6="{ row }">{{ formatDeviceDisplay(row.machine_no) }}</template>
        <template #c0="{ row: item }"><span class="report-name"><AppIcon name="file" size="16" tone="red" />{{ reportName(item) }}</span></template>
        <template #c1="{ row: item }">{{ item.incident_ids.length }} 项 · {{ formatDeviceDisplay(item.machine_no) || '--' }}</template>
        <template #c2="{ row: item }">{{ formatChineseDateTime(item.created_at) }}</template>
        <template #c3="{ row: item }">{{ formatBytes(item.file_size) }}</template>
        <template #c4="{ row: item }">
          <span class="report-status" :class="item.status">{{ reportStatusLabels[item.status] || item.status }}</span>
          <span v-if="item.status === 'failed' && item.error_message" class="report-failure-reason"> · {{ item.error_message }}</span>
        </template>
        <template #c5="{ row: item }">
          <div v-if="item.status === 'completed'" class="report-actions">
            <a v-if="item.download_url" :href="item.download_url">下载</a>
            <a v-if="item.view_url" :href="item.view_url" target="_blank" rel="noopener">预览</a>
            <NPopconfirm internal-trap-focus positive-text="删除报告" negative-text="取消"
              :positive-button-props="{ type: 'error', disabled: loading, loading: deletingReport }"
              :on-positive-click="() => removeReport(item)">
              <template #trigger>
                <NButton text type="error" :disabled="loading" :aria-label="`删除报告 ${reportName(item)}`">删除</NButton>
              </template>
              确认删除“{{ reportName(item) }}”？报告文件和分析将被删除，告警事件会保留。
            </NPopconfirm>
          </div>
          <span v-else>—</span>
        </template>
      </AppReportTable>
      </div>

    </section>
  </div>
</template>

<style scoped>
.report-toggle { display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-2); font-size:var(--font-auxiliary); }
.report-toggle [role="status"] { color:var(--text-color-3); margin-right:var(--space-2); }
.report-toggle [role="alert"] { color:rgb(var(--error-color)); }
.alarm-content-grid>.panel{margin-bottom:0}
.alarm-status-filter{min-height:var(--control-height-compact);display:inline-flex;align-items:center;gap:var(--gap-icon);padding:0 var(--gap-content)}
.alarm-page{--alarm-section-inset:15px;--alarm-section-gap:13px;--alarm-detail-inset:11px;display:grid;gap:var(--space-4);padding-bottom:var(--space-half);color:var(--text-color-1)}.alarm-page>.panel{margin-bottom:0}.alarm-page>.global-error{margin-bottom:0}.alarm-hero{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-4);min-height:0;overflow:hidden;padding:var(--space-4);border:var(--border-width) solid var(--theme-border-color);border-radius:var(--radius-large);background:linear-gradient(90deg,rgb(var(--container-bg-color) / 0.98) 0%,rgb(var(--container-bg-color) / 0.94) 43%,rgb(var(--container-bg-color) / 0.06) 72%),var(--alarm-hero-image) center 46%/cover no-repeat;box-shadow:var(--theme-shadow);animation:surface-in .46s cubic-bezier(.2,.75,.25,1) both}.alarm-hero::after{content:"";position:absolute;inset:0;pointer-events:none;background:transparent}.alarm-hero__copy,.monitor-card{position:relative;z-index:1}.alarm-hero__copy{flex:1 1 320px;min-width:0}.alarm-hero h1{margin:var(--gap-compact) 0;color:var(--text-color-1);font-size:var(--font-page-title);line-height:1.1;letter-spacing:var(--hero-title-tracking)}.monitor-card{flex:1 1 260px;min-width:0;max-width:320px;padding:var(--space-3);border:var(--border-width) solid var(--theme-border-color);border-radius:var(--panel-radius);background:rgb(var(--container-bg-color));box-shadow:var(--theme-shadow);transition:transform .2s ease,box-shadow .2s ease}.monitor-card__head{display:flex;align-items:center;gap:var(--gap-content);padding-bottom:9px;border-bottom:var(--border-width) solid var(--theme-border-color)}.monitor-card__head p{min-width:0;margin:0;overflow-wrap:anywhere}.monitor-card__head small,.monitor-card__head strong{display:block}.monitor-card__head small{color:var(--text-color-3);font-size:var(--font-auxiliary)}.monitor-card__head strong{margin-top:var(--space-half);color:var(--text-color-3);font-size:17px}.monitor-card.ready .monitor-card__head strong{color:rgb(var(--success-color))}.monitor-pulse{flex-shrink:0;width:32px;height:32px;display:grid;place-items:center;color:rgb(var(--error-color));border-radius:50%;background:rgb(var(--error-color) / .1);box-shadow:var(--theme-shadow)}.monitor-card.ready .monitor-pulse{background:rgb(var(--success-color) / .1);box-shadow:var(--theme-shadow)}.monitor-card dl{margin:var(--gap-compact) 0 0}.monitor-card dl div{display:grid;grid-template-columns:55px minmax(0,1fr);gap:var(--gap-compact);padding-top:var(--gap-compact);font-size:var(--font-auxiliary)}.monitor-card dt{color:var(--text-color-3)}.monitor-card dd{min-width:0;margin:0;color:var(--text-color-2);white-space:normal;overflow-wrap:anywhere}.alarm-notice{display:flex;align-items:center;gap:var(--action-row-gap);padding:var(--space-1) 0;color:var(--text-color-1);font-size:var(--font-auxiliary)}.alarm-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--space-4);margin:0}.alarm-kpi{--kpi-color:rgb(var(--info-color));--kpi-soft:rgb(var(--info-color) / .1);position:relative;min-width:0;min-height:96px;padding:var(--space-3);border:var(--border-width) solid var(--theme-border-color);border-top:var(--kpi-accent-width) solid var(--kpi-color);border-radius:var(--panel-radius);background:rgb(var(--container-bg-color));box-shadow:var(--theme-shadow);transition:transform .18s ease,box-shadow .18s ease;animation:surface-in .42s cubic-bezier(.2,.75,.25,1) both;display:grid;grid-template-columns:var(--kpi-icon-size) minmax(0,1fr);align-items:center;gap:var(--space-2) var(--space-3)}.monitor-card:hover,.alarm-kpi:hover{transform:var(--kpi-hover-transform);box-shadow:var(--theme-shadow)}.alarm-kpi:nth-child(2){animation-delay:.04s}.alarm-kpi:nth-child(3){animation-delay:.08s}.alarm-kpi:nth-child(4){animation-delay:.12s}.alarm-kpi:nth-child(5){animation-delay:.16s}.kpi-red{--kpi-color:rgb(var(--error-color));--kpi-soft:rgb(var(--error-color) / .1)}.kpi-indigo{--kpi-color:rgb(var(--primary-color));--kpi-soft:rgb(var(--primary-color) / .1)}.kpi-green{--kpi-color:rgb(var(--success-color));--kpi-soft:rgb(var(--success-color) / .1)}.alarm-kpi__icon{position:relative;z-index:1;--alarm-icon-size:34px;width:var(--alarm-icon-size);height:var(--alarm-icon-size);display:grid;place-items:center;flex:0 0 auto;color:var(--kpi-color);border-radius:50%;background:var(--kpi-soft);transition:transform .2s ease}.alarm-kpi:hover .alarm-kpi__icon{transform:scale(1.08) rotate(-3deg)}.alarm-kpi>div{display:contents}.alarm-kpi>div>span{display:block;color:var(--text-color-1);font-size:var(--font-kpi-label);font-weight:700;white-space:normal;overflow-wrap:anywhere;grid-column:2}.alarm-kpi p{margin:0;color:var(--text-color-1);font-size:var(--font-auxiliary);grid-column:1/-1;min-width:0;overflow-wrap:anywhere}.alarm-kpi p strong{font-size:25px;font-variant-numeric:tabular-nums}.alarm-content-grid{display:grid;grid-template-columns:minmax(0,1fr);align-items:start;gap:var(--space-4)}.alarm-list,.alarm-insights{min-width:0;overflow:hidden;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--panel-radius);background:rgb(var(--container-bg-color));box-shadow:var(--theme-shadow);animation:surface-in .46s cubic-bezier(.2,.75,.25,1) both}.alarm-section-head,.alarm-insights>header{min-height:52px;display:flex;align-items:center;gap:var(--space-4);padding:7px var(--alarm-section-inset);border-bottom:var(--border-width) solid var(--theme-border-color);background:var(--panel-heading-bg)}.alarm-section-title{display:flex;align-items:center;gap:var(--space-2);flex:0 0 auto}.alarm-section-title h2{margin:0;color:var(--text-color-1);font-size:var(--font-section-title)}.section-icon{width:28px;height:28px;display:grid;place-items:center;color:rgb(var(--info-color));border-radius:var(--card-radius);background:rgb(var(--info-color) / .1)}.section-icon.danger{color:rgb(var(--error-color));background:rgb(var(--error-color) / .1)}.alarm-tabs{display:flex;align-items:center;gap:0;margin-left:var(--space-1);min-width:0;max-width:100%;height:auto;overflow:visible}.alarm-tabs :deep(.n-radio-button){flex:1;min-width:0;text-align:center;padding-inline:var(--space-2)}.alarm-refresh-button{min-height:var(--control-height-compact);display:inline-flex;align-items:center;gap:var(--gap-icon);margin-left:auto;padding:0 var(--gap-content)}.alarm-empty-state,.alarm-ai-empty{min-height:116px;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:var(--gap-action);text-align:center}
.alarm-empty-state{padding:var(--panel-inset);background:rgb(var(--container-bg-color))}.alarm-empty-state strong{color:var(--text-color-2);font-size:var(--font-emphasis)}.alarm-empty-state>span:not(.spinner):not(.empty-icon){color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.6}.empty-icon{width:var(--empty-icon-size);height:var(--empty-icon-size);display:grid;place-items:center;color:rgb(var(--success-color));border-radius:50%;background:rgb(var(--success-color) / .1)}.alarm-table-wrap{min-width:0;padding:var(--space-4);overflow-x:auto}.alarm-table-wrap table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}.alarm-table-wrap th,.alarm-table-wrap td{height:45px;padding:var(--space-2) var(--gap-content);border-bottom:var(--border-width) solid var(--theme-border-color);text-align:left;vertical-align:middle;white-space:nowrap}.alarm-table-wrap th{color:var(--text-color-1);background:var(--theme-table-header-color);font-size:var(--font-table-head);font-weight:600;letter-spacing:.2px}.alarm-table-wrap tbody tr{transition:background .15s ease}.alarm-table-wrap tbody tr:hover{background:rgb(var(--layout-bg-color))}.alarm-table-wrap td{color:var(--muted);font-size:var(--font-auxiliary)}.alarm-table-wrap td small{color:var(--muted);white-space:nowrap}.alarm-name{color:var(--text-color-2);font-size:var(--font-auxiliary)}.severity-badge,.incident-state,.report-status{display:inline-flex;align-items:center;gap:var(--gap-icon);padding:var(--space-1) var(--space-2)}.live-state{display:inline-flex;align-items:center;gap:var(--gap-compact)}.report-status.generating{color:rgb(var(--warning-color));background:rgb(var(--warning-color) / .1)}.report-status.failed{color:rgb(var(--error-color));background:rgb(var(--error-color) / .1)}.cause-cell{max-width:100%;overflow:hidden;text-overflow:ellipsis}.report-actions{white-space:nowrap}.report-actions a{margin-right:var(--space-3);color:rgb(var(--info-color));text-decoration:none;font-weight:600}.report-actions a:hover{text-decoration:underline}.report-actions>span{display:inline-block;max-width:100%;overflow:hidden;color:var(--text-color-3);text-overflow:ellipsis;vertical-align:middle}.alarm-insights{padding-bottom:var(--gap-content)}.alarm-insights>header{justify-content:space-between}.alarm-insights>header>span{color:rgb(var(--info-color));font-size:var(--font-auxiliary)}.report-head{justify-content:space-between;flex-wrap:wrap}.report-count{color:rgb(var(--info-color));font-size:var(--font-auxiliary)}.report-table-wrap th,.report-table-wrap td{height:39px}.report-table-wrap th{background:var(--theme-table-header-color)}.report-name{display:inline-flex;align-items:center;gap:var(--space-2);color:var(--text-color-2)}.report-status{border-radius:var(--radius-pill)}.global-error{border-radius:9px}
.alarm-content-grid .alarm-table-wrap th:last-child,.alarm-content-grid .alarm-table-wrap td:last-child{position:sticky;right:0;background:var(--theme-table-header-color);box-shadow:var(--theme-shadow)}.alarm-content-grid .alarm-table-wrap td:last-child{z-index:1}.alarm-content-grid .alarm-table-wrap th:last-child{z-index:2}.alarm-content-grid .alarm-table-wrap tbody tr:hover td:last-child{background:rgb(var(--layout-bg-color))}
@media(max-width:1180px){.alarm-kpi{padding:var(--space-3);display:grid;grid-template-columns:var(--kpi-icon-size) minmax(0,1fr);align-items:center;gap:var(--space-2) var(--space-3)}.alarm-kpi__icon{--alarm-icon-size:30px}.alarm-section-head{flex-wrap:wrap}.alarm-tabs{order:3;width:100%;margin:0}.alarm-refresh-button{margin-left:auto}.alarm-table-wrap table{min-width:960px}}
@media(max-width:900px){.alarm-page,.alarm-content-grid{gap:var(--space-3)}.alarm-hero{padding:var(--space-4)}.alarm-insights{display:grid;grid-template-columns:repeat(3,1fr);padding-bottom:var(--gap-content)}.alarm-insights>header{grid-column:1/-1}}
@media(max-width:620px){.alarm-hero{padding:22px var(--inset-roomy);background:linear-gradient(90deg,rgb(var(--container-bg-color) / 0.96),rgb(var(--container-bg-color) / 0.88)),var(--alarm-hero-image) center/cover}.alarm-hero h1{font-size:var(--font-page-title-mobile)}.monitor-card{width:100%;max-width:none;box-sizing:border-box}.alarm-section-head{position:relative;align-items:flex-start}.alarm-section-title{width:100%}.alarm-refresh-button{position:absolute;right:14px}.alarm-insights{display:block}.alarm-empty-state{min-height:104px;padding:22px var(--space-4)}}
.alarm-ai-panel{display:block;padding-bottom:0}
.report-failure-reason { color:var(--text-color-2); }
.alarm-ai-columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start;gap:var(--space-4);padding:var(--alarm-section-gap) var(--alarm-section-inset) 0}
.alarm-ai-columns>.alarm-ai-section{min-width:0;padding:0}
.alarm-ai-columns>.alarm-ai-section:only-child{grid-column:1/-1}
.alarm-ai-finding>header strong{min-width:0;overflow-wrap:anywhere;color:var(--text-color-1);font-size:var(--font-auxiliary)}
@media(max-width:760px){.alarm-ai-columns{grid-template-columns:minmax(0,1fr)}}
.alarm-ai-summary{padding:var(--alarm-section-inset);border-bottom:var(--border-width) solid var(--theme-border-color);background:rgb(var(--container-bg-color))}.alarm-ai-summary>div{display:flex;align-items:center;gap:var(--space-2)}.alarm-ai-summary>div>strong{color:var(--text-color-1);font-size:var(--font-auxiliary)}.alarm-ai-summary>p{margin:9px 0 0;color:var(--text-color-2);font-size:var(--font-auxiliary);line-height:1.7;overflow-wrap:anywhere}.alarm-ai-summary>a{display:inline-flex;margin-top:9px;color:rgb(var(--info-color));font-size:var(--font-auxiliary);font-weight:700;text-decoration:none}.alarm-ai-summary>a:hover{text-decoration:underline}.alarm-ai-risk{display:inline-flex;align-items:center;min-height:23px;padding:0 var(--space-2);border-radius:var(--radius-pill);color:rgb(var(--warning-color));background:rgb(var(--warning-color) / .1);font-size:var(--font-auxiliary);font-weight:700}.alarm-ai-risk.high{color:rgb(var(--warning-color));background:rgb(var(--warning-color) / .1)}.alarm-ai-risk.critical{color:rgb(var(--error-color));background:rgb(var(--error-color) / .1)}.alarm-ai-section{padding:var(--alarm-section-gap) var(--alarm-section-inset) 0}.alarm-ai-section>h3,.alarm-ai-limitations>h3{margin:0 0 var(--space-2);color:var(--text-color-2);font-size:var(--font-auxiliary)}.alarm-ai-finding{margin-top:var(--space-2);padding:var(--alarm-detail-inset) var(--space-3);border:var(--border-width) solid var(--theme-border-color);border-top:var(--analysis-accent-width) solid var(--analysis-accent);border-radius:var(--report-panel-radius);background:var(--analysis-surface)}.alarm-ai-finding.high,.alarm-ai-finding.warning{border-top-color:var(--analysis-warning-accent)}.alarm-ai-finding.critical{border-top-color:var(--analysis-error-accent)}.alarm-ai-finding>header{display:flex;align-items:flex-start;justify-content:space-between;gap:var(--space-2)}.alarm-ai-finding>header span{flex:0 0 auto;color:var(--text-color-2);font-size:var(--font-auxiliary);font-variant-numeric:tabular-nums}.alarm-ai-finding>p{margin:7px 0 0;color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.65;overflow-wrap:anywhere}.alarm-ai-finding>.alarm-ai-causes{padding-top:7px;border-top:var(--border-width) dashed var(--theme-border-color)}.alarm-ai-causes>strong{margin-right:var(--gap-compact);color:var(--text-color-2)}.alarm-ai-finding>small,.alarm-ai-actions li>small{display:block;margin-top:var(--gap-compact);color:var(--text-color-3);font-size:var(--font-auxiliary)}.alarm-ai-actions ol{display:grid;gap:var(--gap-action);margin:0;padding:0;list-style:none}.alarm-ai-actions li{padding:var(--gap-content) var(--alarm-detail-inset);border:var(--border-width) solid var(--theme-border-color);border-left:var(--analysis-accent-width) solid var(--analysis-accent);border-radius:var(--report-panel-radius);background:var(--analysis-surface)}.alarm-ai-actions li>span{color:rgb(var(--warning-color));font-size:var(--font-auxiliary);font-weight:700}.alarm-ai-actions li>p{margin:var(--space-1) 0 0;color:var(--text-color-2);font-size:var(--font-auxiliary);line-height:1.6;overflow-wrap:anywhere}.alarm-ai-evidence{margin:var(--alarm-section-gap) var(--alarm-section-inset) 0;border:var(--border-width) solid var(--theme-border-color);border-radius:var(--radius-compact);background:rgb(var(--info-color) / .1)}.alarm-ai-evidence summary{padding:var(--gap-content) var(--alarm-detail-inset);color:var(--text-color-2);font-size:var(--font-auxiliary);font-weight:700;cursor:pointer}.alarm-ai-evidence article{display:grid;gap:3px;padding:9px var(--alarm-detail-inset);border-top:var(--border-width) solid var(--theme-border-color)}.alarm-ai-evidence article strong{color:var(--text-color-2);font-size:var(--font-auxiliary);overflow-wrap:anywhere}.alarm-ai-evidence article span,.alarm-ai-evidence article small{color:var(--text-color-3);font-size:var(--font-auxiliary)}.alarm-ai-limitations{margin:var(--alarm-section-gap) var(--alarm-section-inset) 0;padding:var(--gap-content) var(--alarm-detail-inset);border-radius:var(--radius-compact);background:var(--theme-hover-color)}.alarm-ai-limitations ul{margin:0;padding-left:17px;color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.6}.alarm-ai-disclaimer{margin:var(--space-3) var(--alarm-section-inset) var(--inset-compact);color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.6}.alarm-ai-empty{padding:var(--space-6) var(--inset-roomy)}.alarm-ai-empty strong{color:var(--text-color-2);font-size:var(--font-auxiliary)}.alarm-ai-empty>span:last-child{max-width:270px;color:var(--text-color-3);font-size:var(--font-auxiliary);line-height:1.6}
@media(max-width:900px){.alarm-ai-panel{display:block}.alarm-ai-summary,.alarm-ai-section,.alarm-ai-limitations,.alarm-ai-disclaimer,.alarm-ai-evidence{max-width:none}}
@media(prefers-reduced-motion:reduce){.alarm-hero,.alarm-kpi,.alarm-list,.alarm-insights{animation:none}}
/* Keep incident rows on shared table typography; reports and AI use the larger scale. */
.alarm-page .report-table-wrap th{font-size:var(--font-body)!important}
.alarm-page .report-table-wrap td{font-size:var(--font-emphasis)!important}
.alarm-page .report-table-wrap .report-status{font-size:var(--font-auxiliary)}
.alarm-page .alarm-section-title h2,.alarm-page .alarm-ai-summary>div>strong,.alarm-page .alarm-ai-section>h3,.alarm-page .alarm-ai-limitations>h3,.alarm-page .alarm-ai-finding>header strong{font-size:var(--font-section-title)}
.alarm-page .alarm-ai-summary>p,.alarm-page .alarm-ai-finding>p,.alarm-page .alarm-ai-actions li>p,.alarm-page .alarm-ai-limitations ul,.alarm-page .alarm-ai-evidence article strong{font-size:var(--font-emphasis);line-height:1.75}
.alarm-page .alarm-ai-summary>a,.alarm-page .alarm-ai-risk,.alarm-page .alarm-ai-finding>header span,.alarm-page .alarm-ai-finding>small,.alarm-page .alarm-ai-actions li>small,.alarm-page .alarm-ai-actions li>span,.alarm-page .alarm-ai-evidence summary,.alarm-page .alarm-ai-evidence article span,.alarm-page .alarm-ai-evidence article small,.alarm-page .alarm-ai-disclaimer,.alarm-page .alarm-insights>header>span,.alarm-page .report-count,.alarm-page .monitor-card dl div{font-size:var(--font-auxiliary)}
.alarm-page .alarm-ai-empty strong{font-size:var(--font-section-title)}
.alarm-page .alarm-ai-empty>span:last-child,.alarm-page .alarm-empty-state>span:not(.spinner):not(.empty-icon){font-size:var(--font-emphasis)}
.alarm-page .alarm-ai-finding>header,.alarm-page .alarm-insights>header{flex-wrap:wrap}
.alarm-page .alarm-ai-evidence article{overflow-wrap:anywhere}
.alarm-ai-panel { container:alarm-analysis / inline-size; border-color:var(--analysis-border); background:var(--analysis-panel-bg); }
.alarm-ai-panel .alarm-ai-summary {
  position:relative; isolation:isolate; overflow:hidden; margin:var(--space-3);
  border:var(--border-width) solid color-mix(in srgb,var(--analysis-accent) 22%,var(--analysis-surface)); border-radius:var(--report-panel-radius);
  background:linear-gradient(105deg,var(--analysis-hero-start),var(--analysis-hero-end));
}
.alarm-ai-summary::before {
  content:''; position:absolute; z-index:-1; inset:0 0 0 auto; width:34%;
  background:linear-gradient(95deg,var(--analysis-hero-end),transparent 46%),
    url('../assets/home-laser-cutting.webp') 78% 57% / auto 165% no-repeat;
}
.alarm-ai-summary > p { max-width:68%; }
.alarm-ai-metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--space-3); margin:0 var(--space-3); }
.alarm-ai-metric {
  --alarm-analysis-accent:var(--info-color);
  min-width:0; display:grid; grid-template-columns:var(--analysis-icon-size) minmax(0,1fr); gap:var(--space-half) var(--gap-content); padding:var(--space-3);
  border:var(--border-width) solid var(--theme-border-color); border-radius:var(--report-panel-radius);
  background:rgb(var(--container-bg-color)); box-shadow:var(--theme-shadow);
}
.alarm-ai-metric--error { --alarm-analysis-accent:var(--error-color); }
.alarm-ai-metric--warning { --alarm-analysis-accent:var(--warning-color); }
.alarm-ai-metric > span { grid-row:1/3; display:grid; place-items:center; border-radius:var(--card-radius); color:rgb(var(--alarm-analysis-accent)); background:rgb(var(--alarm-analysis-accent) / .1); }
.alarm-ai-metric dt { font-size:var(--font-auxiliary); color:var(--text-color-2); }
.alarm-ai-metric dd { margin:0; font-weight:700; font-size:var(--font-kpi-value); line-height:1.2; }
.alarm-ai-metric dd small { font-size:var(--font-auxiliary); }
.alarm-ai-section > h3 { border-left:var(--analysis-heading-accent) solid var(--analysis-accent); padding-left:var(--space-2); }
.alarm-ai-evidence { padding:var(--space-3); }
@container alarm-analysis (max-width:620px) {
  .alarm-ai-metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .alarm-ai-summary::before { opacity:.2; }
  .alarm-ai-summary > p { max-width:100%; }
}
.alarm-page .alarm-table-wrap:not(.report-table-wrap) :is(.alarm-name,td small,.severity-badge,.incident-state,.report-status){font-size:inherit}
.alarm-page { container: alarm-page / inline-size; }
@container alarm-page (max-width:840px) { .alarm-kpis { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@container alarm-page (max-width:480px) { .alarm-kpis { grid-template-columns:minmax(0,1fr); } }
@media (max-width:560px){.alarm-table-wrap{padding:var(--space-3)}}
.alarm-monitors{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:var(--space-3);flex:3 1 700px;min-width:0}
.alarm-monitors .monitor-card{max-width:none;margin:0;box-sizing:border-box}
.alarm-monitors .monitor-card__head p{display:flex;align-items:center;justify-content:space-between;gap:var(--gap-compact);flex:1}
.alarm-monitors .monitor-card__head small{font-size:var(--font-emphasis);color:var(--text-color-1)}
</style>
