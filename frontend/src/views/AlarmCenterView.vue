<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { ChevronLeft, ChevronRight, RefreshCw, Sparkles } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Empty } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import { Switch } from '@/components/ui/switch'
import AlarmDurationRuler from '@/components/alarms/AlarmDurationRuler.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { alarmPageSize } from '../api/alarms'
import type { AlarmCenterIncident, AlarmCenterReport } from '../api/generated/types.gen'
import { useAlarmCenter } from '../composables/useAlarmCenter'
import type { AlarmIncident, AlarmReport } from '../types/alarms'
import { alarmConfidencePercent } from '../utils/alarmAnalysis.ts'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'

const reportTabButton = ref<HTMLButtonElement | null>(null)
const {
  reportEnabled, reportConfigBusy, reportConfigError, toggleReportGeneration,
  shown, loading, error, loadData, monitors, incidents, reportItems, currentTime,
  activeSeverity, onlyOpen, selectSeverity, resetFilters, toggleOpenFilter,
  incidentPage, reportPage, incidentSummary, reportSummary, changeIncidentPage, changeReportPage,
  deletingReport, deleteError, deleteReport,
} = useAlarmCenter()

const activeView = ref<'triage' | 'reports'>('triage')
const selectedId = ref('')
const expandedAnalysis = ref(false)

const failedMachines = computed(() => monitors.value.filter(m => !m.status).map(m => formatDeviceDisplay(m.name)))
const disabledMachines = computed(() => monitors.value.filter(m => m.status && !m.status.enabled).map(m => formatDeviceDisplay(m.name)))
const hasMonitorBlindSpot = computed(() => failedMachines.value.length > 0 || disabledMachines.value.length > 0)
const blindSpotText = computed(() => {
  const parts: string[] = []
  if (failedMachines.value.length) parts.push(`${failedMachines.value.join('、')} 读取失败`)
  if (disabledMachines.value.length) parts.push(`${disabledMachines.value.join('、')} 监控未启用`)
  return `${parts.join('，')}，当前告警不含上述设备`
})

watch(() => disabledMachines.value.join('、'), (names, _, onCleanup) => {
  if (!names) return
  const id = toast.warning(`${names} 监控未启用，当前告警不含上述设备`, { duration: 4000 })
  onCleanup(() => toast.dismiss(id))
}, { immediate: true })

const openCount = computed(() => incidentSummary.value.open_count)
const severityRank: Record<string, number> = { critical: 0, high: 1, warning: 2 }
const severityLabels: Record<string, string> = { warning: '提示', high: '一般', critical: '严重' }
const reportStatusLabels: Record<string, string> = { generating: '生成中', completed: '已生成', failed: '生成失败' }

const severityOptions = computed(() => [
  { value: 'all', label: '全部', count: incidentSummary.value.all_total },
  { value: 'critical', label: '严重', count: incidentSummary.value.severity_counts.critical || 0 },
  { value: 'high', label: '一般', count: incidentSummary.value.severity_counts.high || 0 },
  { value: 'warning', label: '提示', count: incidentSummary.value.severity_counts.warning || 0 },
])

const mappedIncidents = computed(() => incidents.value.map(item => ({
  ...item,
  reportDisplay: incidentReportDisplay(item),
})))
const openIncidents = computed(() => mappedIncidents.value
  .filter(item => item.status === 'open')
  .sort((a, b) => (severityRank[a.severity] ?? 9) - (severityRank[b.severity] ?? 9)))
const closedIncidents = computed(() => mappedIncidents.value.filter(item => item.status !== 'open'))

// Auto-select the highest-priority open incident so managers see causes at 0 clicks.
watch(mappedIncidents, list => {
  if (!list.length) {
    selectedId.value = ''
    return
  }
  if (list.some(item => item.incident_id === selectedId.value)) return
  const firstOpen = list
    .filter(item => item.status === 'open')
    .sort((a, b) => (severityRank[a.severity] ?? 9) - (severityRank[b.severity] ?? 9))
    .at(0)
  selectedId.value = firstOpen ? firstOpen.incident_id : (list.at(0)?.incident_id ?? '')
}, { immediate: true })

const selectedIncident = computed(() => mappedIncidents.value.find(item => item.incident_id === selectedId.value) ?? null)

const latestAiReport = computed(() => shown.value?.latest_model_report ?? null)
const latestAiAnalysis = computed(() => latestAiReport.value?.analysis ?? null)
watch(() => latestAiReport.value?.report_id, () => { expandedAnalysis.value = false })

const aiMatchesSelected = computed(() => {
  if (!latestAiReport.value || !selectedIncident.value) return false
  return latestAiReport.value.incident_ids.includes(selectedIncident.value.incident_id)
})
const aiLinkedVisibleId = computed(() => {
  if (!latestAiReport.value) return ''
  const match = mappedIncidents.value.find(item => latestAiReport.value?.incident_ids.includes(item.incident_id))
  return match?.incident_id ?? ''
})

function severityTone(severity: string) {
  if (severity === 'critical') return { dot: 'var(--home-err)', text: 'var(--home-err-text)' }
  if (severity === 'high') return { dot: 'var(--home-weld)', text: 'var(--home-weld-text)' }
  return { dot: 'var(--home-prof)', text: 'var(--home-prof-text)' }
}

function formatBytes(value: number | null | undefined) {
  if (!value) return '--'
  return value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(value / 1024)} KB`
}

function durationLabel(item: AlarmCenterIncident) {
  const seconds = item.status === 'closed' ? item.closed_duration_seconds
    : item.first_start_time ? (currentTime.value.getTime() - Date.parse(item.first_start_time)) / 1000 : null
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '--'
  const minutes = Math.floor(seconds / 60)
  if (!minutes) return seconds === 0 ? '0 分钟' : '不足 1 分钟'
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const remain = minutes % 60
  return hours < 24 ? `${hours} 小时 ${remain} 分钟` : `${Math.floor(hours / 24)} 天 ${hours % 24} 小时`
}

function shortTime(value: string | null | undefined) {
  if (!value) return '--'
  const full = formatChineseDateTime(value).replace('年', '-').replace('月', '-').replace('日', '')
  const match = full.match(/(\d{2}-\d{2}\s+\d{2}:\d{2})/)
  return match ? match[1] : full
}

function shortClock(value: string | null | undefined) {
  if (!value) return '--'
  const full = formatChineseDateTime(value)
  const match = full.match(/(\d{2}:\d{2})/)
  return match ? match[1] : full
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
      ? { label: '查看报告', url: item.report_view_url, title: '查看已生成的告警报告', state: 'completed' }
      : { label: '报告不可用', title: '报告记录已完成，但尚无可用的查看文件', state: 'unavailable' }
  }
  return {
    label: reportStatusLabels[item.report_status] || '状态未知',
    title: item.report_error_message || (item.report_status === 'generating' ? '报告正在生成，完成后可查看' : '请在报告档案中查看'),
    state: item.report_status,
  }
}

function alarmText(value: string) {
  return formatDeviceDisplay(value.replace(/\s*(?:(?:根据|依据)\s*\[?E\d{3,}\]?\s*[，,]|（依据\s*\[E\d+\](?:、\[E\d+\])*）|\[E\d+\])/g, '').trim())
}

function priorityLabel(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number) ? `优先级 ${number}` : '建议措施'
}

function selectFromRuler(id: string) {
  selectedId.value = id
  activeView.value = 'triage'
}

function jumpToOpenFilter() {
  activeView.value = 'triage'
  if (!onlyOpen.value) toggleOpenFilter()
}

async function removeReport(item: AlarmCenterReport) {
  if (!await deleteReport(item)) return false
  await nextTick()
  reportTabButton.value?.focus()
  return true
}

const hasActiveFilter = computed(() => onlyOpen.value || activeSeverity.value !== 'all')

const reportTableColumns = [
  { key: 'c0', title: '报告名称', minWidth: 240, align: 'left', fixed: 'left' },
  { key: 'c6', title: '设备名称', width: 120, align: 'left' },
  { key: 'c1', title: '关联事件', width: 140, align: 'left' },
  { key: 'c2', title: '生成时间', width: 184, align: 'left' },
  { key: 'c3', title: '文件大小', width: 100, align: 'right' },
  { key: 'c4', title: '状态', width: 104, align: 'left' },
  { key: 'c5', title: '操作', width: 164, align: 'right', fixed: 'right' },
] as const
</script>

<template>
  <div class="alarm-page grid min-w-0 gap-6">
    <!-- 1. Open-Canvas Header + Inline Real Machine Status Dots (zero outer box) -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2 min-w-0">
        <h1 class="text-2xl font-semibold tracking-tight text-foreground">智能告警中心</h1>
        <span v-if="monitors.length" class="hidden h-4 w-px bg-border sm:inline-block" aria-hidden="true" />
        <div v-if="monitors.length" class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs" aria-label="设备监控状态">
          <span
            v-for="{ device_id, name, status } in monitors"
            :key="device_id"
            class="inline-flex items-center gap-1.5"
            :title="status ? `统计起点 ${formatChineseDateTime(status.monitor_start_at)} · 游标 #${status.last_alarm_id}` : '监控数据读取失败'"
          >
            <i
              class="size-1.5 shrink-0 rounded-full"
              :style="{
                background: !status ? 'var(--home-err)' : !status.enabled ? 'var(--home-prof)' : status.worker_running ? 'var(--home-ok)' : 'var(--home-weld)',
              }"
              aria-hidden="true"
            />
            <span :class="!status?.enabled ? 'text-muted-foreground' : 'text-foreground/85'">
              {{ formatDeviceDisplay(name).replace('切割机', '') }}
            </span>
            <span v-if="!status" style="color: var(--home-err-text)">异常</span>
            <span v-else-if="!status.enabled" class="text-muted-foreground">未启用</span>
            <span v-else class="font-mono text-muted-foreground tabular-nums">{{ shortClock(status.last_success_at) }}</span>
          </span>
        </div>
      </div>

      <Button size="sm" variant="outline" :loading="loading" @click="loadData()">
        <RefreshCw v-if="!loading" class="size-3.5" />{{ loading ? '刷新中' : '刷新数据' }}
      </Button>
    </header>

    <!-- Honest blind-spot / error banners (never hide missing coverage) -->
    <div
      v-if="error"
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs"
      style="background: var(--home-err-soft); color: var(--home-err-text)"
      role="alert"
    >
      <span><strong>告警数据读取失败</strong> · {{ error }}{{ monitors.length ? '（当前显示上次成功读取的数据）' : '（当前状态未知）' }}</span>
      <Button size="xs" variant="outline" class="bg-card" @click="loadData()">重试</Button>
    </div>
    <div
      v-else-if="failedMachines.length"
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs"
      style="background: var(--home-err-soft); color: var(--home-err-text)"
      role="alert"
    >
      <span>{{ failedMachines.join('、') }} 监控读取失败，以下统计仅包含读取成功的设备。</span>
      <Button size="xs" variant="outline" class="bg-card" @click="loadData()">重试</Button>
    </div>
    <!-- 2. Signature Instrument: Live Elapsed-Duration Ruler (single flat card, zero nesting) -->
    <AlarmDurationRuler
      :incidents="incidents"
      :open-count="openCount"
      :all-total="incidentSummary.all_total"
      :report-count="reportSummary.completed_count"
      :has-monitor-blind-spot="hasMonitorBlindSpot"
      :blind-spot-text="blindSpotText"
      :current-time="currentTime"
      :selected-id="selectedId"
      :loading="loading"
      :error="error"
      :duration-label="durationLabel"
      @select="selectFromRuler"
      @filter-open="jumpToOpenFilter"
      @retry="loadData()"
    />

    <!-- 3. Clean Underline View Switch + Quiet Filters -->
    <section class="grid min-w-0 gap-4">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b" style="border-color: var(--surface-edge)">
        <div class="flex items-center gap-6 text-[13px]" role="tablist" aria-label="告警中心视图">
          <button
            type="button"
            role="tab"
            data-slot="view-tab"
            :aria-selected="activeView === 'triage'"
            class="view-tab inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent pb-2.5 outline-none"
            @click="activeView = 'triage'"
          >
            <span>事件排查</span>
            <span class="rounded px-1.5 py-0.5 text-xs font-medium tabular-nums text-muted-foreground" style="background: var(--tab-chip-bg)">
              {{ incidentSummary.all_total }}
            </span>
          </button>
          <button
            ref="reportTabButton"
            type="button"
            role="tab"
            data-slot="view-tab"
            :aria-selected="activeView === 'reports'"
            class="view-tab inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent pb-2.5 outline-none"
            @click="activeView = 'reports'"
          >
            <span>报告档案</span>
            <span class="rounded px-1.5 py-0.5 text-xs font-medium tabular-nums text-muted-foreground" style="background: var(--tab-chip-bg)">
              {{ reportSummary.total }}
            </span>
          </button>
        </div>

        <div v-if="activeView === 'triage'" class="flex flex-wrap items-center gap-2 pb-2">
          <div class="severity-track inline-flex flex-wrap items-center gap-0.5 rounded-lg p-0.5" role="group" aria-label="按告警级别筛选">
            <button
              v-for="opt in severityOptions"
              :key="opt.value"
              type="button"
              data-slot="severity-pill"
              class="severity-pill h-7 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-xs outline-none transition-colors"
              :aria-pressed="activeSeverity === opt.value"
              :disabled="loading"
              @click="selectSeverity(opt.value)"
            >
              {{ opt.label }}<span v-if="opt.count > 0 && opt.value !== 'all'" class="ml-1 tabular-nums opacity-65">{{ opt.count }}</span>
            </button>
          </div>

          <Button
            size="sm"
            variant="outline"
            class="alarm-status-filter h-8 gap-1.5 rounded-lg px-2.5 text-xs"
            type="button"
            :aria-pressed="onlyOpen"
            :disabled="loading"
            @click="toggleOpenFilter"
          >
            <i class="size-1.5 rounded-full" style="background: var(--home-err)" aria-hidden="true" />
            当前异常（{{ openCount }}）
          </Button>

          <Button
            v-if="hasActiveFilter"
            size="xs"
            variant="ghost"
            :disabled="loading"
            @click="resetFilters"
          >
            清除
          </Button>
        </div>
      </div>

      <!-- VIEW 1: Single Zero-Nesting Split Card (Hairline List | Open Editorial Details & AI) -->
      <Card v-if="activeView === 'triage'" class="split-card grid min-w-0 grid-cols-1 gap-0 overflow-hidden rounded-2xl p-0 lg:grid-cols-12">
        <!-- Left Panel (keeps .alarm-list, .alarm-name, role="group", role="row" for existing tests) -->
        <div class="alarm-list flex min-w-0 flex-col border-b lg:col-span-7 lg:border-b-0 lg:border-r" style="border-color: var(--surface-edge)">
          <div v-if="loading && !incidents.length" class="flex min-h-48 flex-col items-center justify-center gap-2 p-6 text-xs text-muted-foreground" role="status">
            <Spinner aria-hidden="true" />
            <span>正在读取告警事件…</span>
          </div>
          <div v-else-if="error && !incidents.length" class="flex min-h-48 flex-col items-center justify-center gap-1 p-6 text-center" role="status">
            <strong class="text-sm font-medium text-foreground">告警事件读取失败</strong>
            <span class="text-xs text-muted-foreground">当前告警状态未知，请重试读取。</span>
          </div>
          <Empty v-else-if="!mappedIncidents.length" class="min-h-48 gap-1 p-6 md:p-6" role="status">
            <span class="empty-check flex size-9 items-center justify-center rounded-full" style="background: var(--home-cut-soft); color: var(--home-ok-text)">
              <AppIcon name="check" :size="18" tone="current" />
            </span>
            <strong class="text-sm font-medium text-foreground">当前筛选下暂无告警</strong>
            <span class="text-xs text-muted-foreground">{{ hasActiveFilter ? '可清除筛选查看全部记录' : '设备运行状态见页头' }}</span>
          </Empty>

          <div v-else class="flex-1" role="group" aria-label="切割机告警事件">
            <template v-if="openIncidents.length">
              <div class="group-heading px-5 py-2 text-xs font-medium" style="color: var(--home-err-text)">
                待处理 · {{ openIncidents.length }}
              </div>
              <button
                v-for="item in openIncidents"
                :key="item.incident_id"
                type="button"
                role="row"
                data-slot="incident-row"
                :aria-current="selectedId === item.incident_id ? 'true' : undefined"
                class="inc-row flex w-full cursor-pointer items-center gap-3 border-0 border-b bg-transparent px-5 py-4 text-left outline-none last:border-b-0"
                style="border-color: var(--surface-edge)"
                @click="selectedId = item.incident_id"
              >
                <span class="inc-bar" :style="{ background: severityTone(item.severity).dot }" aria-hidden="true" />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2">
                    <span class="alarm-name truncate text-sm font-semibold text-foreground">{{ item.alarm_desc || '--' }}</span>
                    <span v-if="item.alarm_code || item.alarm_type" class="shrink-0 font-mono text-xs text-muted-foreground">
                      {{ item.alarm_code || item.alarm_type }}
                    </span>
                  </div>
                  <div class="mt-1 truncate text-xs text-muted-foreground">
                    {{ formatDeviceDisplay(item.machine_no) || '--' }} · {{ shortTime(item.first_start_time) }}
                  </div>
                </div>
                <div class="shrink-0 text-right tabular-nums">
                  <div class="text-xs font-medium" :style="{ color: severityTone(item.severity).text }">{{ durationLabel(item) }}</div>
                  <div class="mt-1 text-xs text-muted-foreground">{{ severityLabels[item.severity] || item.severity }}</div>
                </div>
              </button>
            </template>

            <template v-if="closedIncidents.length">
              <div
                class="group-heading px-5 py-2 text-xs font-medium text-muted-foreground"
                :class="{ 'border-t': openIncidents.length > 0 }"
                style="border-color: var(--surface-edge)"
              >
                已恢复 · {{ closedIncidents.length }}
              </div>
              <button
                v-for="item in closedIncidents"
                :key="item.incident_id"
                type="button"
                role="row"
                data-slot="incident-row"
                :aria-current="selectedId === item.incident_id ? 'true' : undefined"
                class="inc-row flex w-full cursor-pointer items-center gap-3 border-0 border-b bg-transparent px-5 py-3 text-left outline-none last:border-b-0"
                style="border-color: var(--surface-edge)"
                @click="selectedId = item.incident_id"
              >
                <span class="inc-bar" style="background: transparent" aria-hidden="true" />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2">
                    <span class="alarm-name truncate text-[13px] font-medium text-foreground/85">{{ item.alarm_desc || '--' }}</span>
                    <span v-if="item.alarm_code || item.alarm_type" class="shrink-0 font-mono text-xs text-muted-foreground">
                      {{ item.alarm_code || item.alarm_type }}
                    </span>
                  </div>
                  <div class="mt-0.5 truncate text-xs text-muted-foreground">
                    {{ formatDeviceDisplay(item.machine_no) || '--' }} · {{ shortTime(item.first_start_time) }}
                  </div>
                </div>
                <div class="shrink-0 text-right tabular-nums">
                  <div class="text-xs font-medium text-foreground/75">已恢复</div>
                  <div class="mt-0.5 text-xs text-muted-foreground">{{ durationLabel(item) }}</div>
                </div>
              </button>
            </template>
          </div>

          <footer class="flex items-center justify-between border-t px-5 py-2.5 text-xs text-muted-foreground" style="border-color: var(--surface-edge)">
            <span class="tabular-nums">共 {{ incidentSummary.total }} 条</span>
            <div class="flex items-center gap-1.5">
              <Button
                size="icon-xs"
                variant="outline"
                class="size-6"
                aria-label="上一页"
                :disabled="loading || incidentPage <= 1"
                @click="changeIncidentPage(incidentPage - 1)"
              >
                <ChevronLeft class="size-3.5" />
              </Button>
              <span class="px-1.5 font-mono text-foreground tabular-nums">{{ incidentPage }} / {{ incidentSummary.page_count }}</span>
              <Button
                size="icon-xs"
                variant="outline"
                class="size-6"
                aria-label="下一页"
                :disabled="loading || incidentPage >= incidentSummary.page_count"
                @click="changeIncidentPage(incidentPage + 1)"
              >
                <ChevronRight class="size-3.5" />
              </Button>
            </div>
          </footer>
        </div>

        <!-- Right Panel: Open Editorial Selected Details + Hairline-Separated Latest AI Analysis -->
        <aside class="flex min-w-0 flex-col lg:col-span-5" aria-label="事件详情与AI分析">
          <!-- Selected Incident Details -->
          <div class="space-y-4 p-5 sm:p-6">
            <div v-if="!selectedIncident" class="py-10 text-center text-xs text-muted-foreground">
              选择左侧事件查看详情
            </div>
            <template v-else>
              <div class="flex items-center justify-between gap-2 text-xs">
                <span class="inline-flex items-center gap-1.5 font-medium" :style="{ color: severityTone(selectedIncident.severity).text }">
                  <i class="size-2 rounded-full" :style="{ background: severityTone(selectedIncident.severity).dot }" aria-hidden="true" />
                  {{ severityLabels[selectedIncident.severity] || selectedIncident.severity }}
                </span>
                <span
                  class="font-medium tabular-nums"
                  :style="{ color: selectedIncident.status === 'open' ? 'var(--home-err-text)' : 'var(--home-ok-text)' }"
                >
                  {{ selectedIncident.status === 'open' ? `持续 ${durationLabel(selectedIncident)}` : `已恢复 · ${durationLabel(selectedIncident)}` }}
                </span>
              </div>

              <div>
                <h2 class="text-xl font-semibold leading-snug tracking-tight text-foreground">{{ selectedIncident.alarm_desc || '--' }}</h2>
                <p class="mt-1 text-xs text-muted-foreground">
                  {{ formatDeviceDisplay(selectedIncident.machine_no) || '--' }}
                  <span v-if="selectedIncident.alarm_code || selectedIncident.alarm_type" class="font-mono"> · {{ selectedIncident.alarm_code || selectedIncident.alarm_type }}</span>
                  · 报告：
                  <a
                    v-if="selectedIncident.reportDisplay.url"
                    :href="selectedIncident.reportDisplay.url"
                    target="_blank"
                    rel="noopener"
                    class="font-medium underline-offset-4 hover:underline"
                    style="color: var(--home-cut-text)"
                    :title="selectedIncident.reportDisplay.title"
                  >
                    {{ selectedIncident.reportDisplay.label }} ↗
                  </a>
                  <span v-else :title="selectedIncident.reportDisplay.title">{{ selectedIncident.reportDisplay.label }}</span>
                </p>
              </div>

              <dl class="grid grid-cols-2 gap-x-4 gap-y-4 pt-1 text-xs">
                <div>
                  <dt class="text-muted-foreground">发生时间</dt>
                  <dd class="mt-1 font-mono font-medium text-foreground tabular-nums">{{ shortTime(selectedIncident.first_start_time) }}</dd>
                </div>
                <div>
                  <dt class="text-muted-foreground">发现时间</dt>
                  <dd class="mt-1 font-mono font-medium text-foreground tabular-nums">{{ shortTime(selectedIncident.first_seen_at) }}</dd>
                </div>
                <div class="col-span-2">
                  <dt class="text-muted-foreground">可能原因</dt>
                  <dd class="mt-1 text-[13px] leading-relaxed text-foreground/85">{{ possibleCause(selectedIncident) }}</dd>
                </div>
              </dl>
            </template>
          </div>

          <!-- Latest AI Analysis (strictly attributed, zero misattribution) -->
          <div class="flex-1 space-y-3 border-t p-5 sm:p-6" style="border-color: var(--surface-edge)" aria-labelledby="alarm-insights-title">
            <div class="flex items-center justify-between gap-2 text-xs">
              <h2 id="alarm-insights-title" class="inline-flex items-center gap-1.5 font-semibold" style="color: var(--home-cut-text)">
                <Sparkles class="size-3.5" aria-hidden="true" />
                最新 AI 分析
              </h2>
              <span v-if="latestAiReport && aiMatchesSelected" class="font-medium" style="color: var(--home-cut-text)">
                ● 对应当前事件
              </span>
              <button
                v-else-if="latestAiReport && aiLinkedVisibleId"
                type="button"
                data-slot="locate-ai"
                class="cursor-pointer border-0 bg-transparent p-0 font-medium text-foreground/80 underline-offset-4 hover:text-foreground hover:underline"
                @click="selectedId = aiLinkedVisibleId"
              >
                定位关联事件 ↗
              </button>
              <a
                v-else-if="latestAiReport?.view_url"
                :href="latestAiReport.view_url"
                target="_blank"
                rel="noopener"
                class="font-medium text-foreground/80 underline-offset-4 hover:text-foreground hover:underline"
              >
                查看报告 ↗
              </a>
            </div>

            <div v-if="loading && !latestAiReport" class="flex items-center gap-2 py-4 text-xs text-muted-foreground" role="status">
              <Spinner aria-hidden="true" />
              <span>正在读取模型分析…</span>
            </div>
            <p v-else-if="error && !latestAiReport" class="py-4 text-xs text-muted-foreground" role="status">
              模型分析读取失败，请重试。
            </p>
            <template v-else-if="latestAiAnalysis && latestAiReport">
              <p class="text-xs text-muted-foreground">
                {{ formatDeviceDisplay(latestAiReport.machine_no) }} · <span class="font-mono">{{ shortTime(latestAiReport.completed_at || latestAiReport.created_at) }}</span>
              </p>
              <p class="text-[13px] leading-relaxed text-foreground">{{ alarmText(latestAiAnalysis.summary) }}</p>

              <div v-if="latestAiAnalysis.findings.length" class="space-y-2.5 pt-1">
                <div
                  v-for="(finding, index) in latestAiAnalysis.findings.slice(0, expandedAnalysis ? undefined : 2)"
                  :key="`${finding.title}-${index}`"
                  class="space-y-1"
                >
                  <div class="flex items-center justify-between gap-2 text-xs">
                    <span class="min-w-0 truncate text-foreground/85" :title="alarmText(finding.analysis)">
                      <span class="mr-1.5 font-mono" :style="{ color: severityTone(finding.severity).text }">0{{ index + 1 }}</span>
                      {{ alarmText(finding.title) }}
                    </span>
                    <span v-if="alarmConfidencePercent(finding.confidence) !== null" class="shrink-0 font-mono font-medium tabular-nums" :style="{ color: severityTone(finding.severity).text }">
                      {{ alarmConfidencePercent(finding.confidence) }}%
                    </span>
                  </div>
                  <div v-if="alarmConfidencePercent(finding.confidence) !== null" class="h-1 w-full overflow-hidden rounded-full" style="background: var(--tab-chip-bg)">
                    <div
                      class="h-full rounded-full"
                      :style="{
                        width: `${alarmConfidencePercent(finding.confidence)}%`,
                        background: finding.severity === 'critical' ? 'var(--home-err)' : finding.severity === 'high' ? 'var(--home-weld)' : 'var(--home-cut)',
                      }"
                    />
                  </div>
                </div>
              </div>

              <div v-if="expandedAnalysis && latestAiAnalysis.actions.length" class="space-y-2 pt-2">
                <div
                  v-for="(action, index) in latestAiAnalysis.actions"
                  :key="`${action.priority}-${index}`"
                  class="text-xs leading-relaxed text-muted-foreground"
                >
                  <span class="mr-1.5 font-medium text-foreground">{{ priorityLabel(action.priority) }}</span>
                  {{ alarmText(action.action) }}
                </div>
              </div>

              <div class="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs">
                <button
                  v-if="latestAiAnalysis.findings.length > 2 || latestAiAnalysis.actions.length > 0"
                  type="button"
                  data-slot="toggle-ai"
                  class="cursor-pointer border-0 bg-transparent p-0 font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
                  :aria-expanded="expandedAnalysis"
                  @click="expandedAnalysis = !expandedAnalysis"
                >
                  {{ expandedAnalysis ? '收起' : `展开详情（${latestAiAnalysis.findings.length} 项发现）` }}
                </button>
                <span class="text-muted-foreground" title="模型结论仅用于辅助排查，安全处置以现场规程和授权人员判断为准。">
                  模型结论仅辅助排查，以现场规程为准
                </span>
              </div>
            </template>
            <div v-else class="py-4 text-xs text-muted-foreground" role="status">
              {{ shown?.generating ? '新的告警报告正在生成，完成后将在此展示。' : reportEnabled === false ? '自动生成已暂停，暂无新的模型分析。' : '暂无可展示的模型分析。' }}
            </div>
          </div>
        </aside>
      </Card>

      <!-- VIEW 2: Clean PDF Report Archive -->
      <Card v-else class="report-card min-w-0 gap-0 overflow-hidden rounded-2xl p-0" aria-label="实体告警报告">
        <header class="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3.5" style="border-color: var(--surface-edge)">
          <div class="flex items-baseline gap-2.5">
            <h2 class="text-sm font-semibold text-foreground">实体告警报告</h2>
            <span class="text-xs text-muted-foreground tabular-nums">共 {{ reportSummary.total }} 份</span>
          </div>

          <div class="flex flex-wrap items-center gap-2.5 text-xs text-muted-foreground">
            <span v-if="reportConfigError" style="color: var(--home-err-text)" role="alert">{{ reportConfigError }}</span>
            <span v-else-if="reportEnabled === false" role="status">已暂停，开启后将补生成</span>
            <span>自动生成</span>
            <Switch
              aria-label="自动生成所有切割机的实体告警报告"
              :model-value="reportEnabled === true"
              :disabled="reportConfigBusy || reportEnabled === null"
              :aria-busy="reportConfigBusy"
              class="data-[state=checked]:bg-foreground [&_[data-slot=switch-thumb]]:data-[state=checked]:bg-background"
              @update:model-value="toggleReportGeneration"
            />
          </div>
        </header>

        <div v-if="deleteError" class="border-b px-5 py-2.5 text-xs" style="border-color: var(--surface-edge); color: var(--home-err-text)" role="alert">
          删除报告失败，{{ deleteError }}
        </div>

        <div v-if="loading && !reportItems.length" class="flex min-h-40 items-center justify-center gap-2 p-6 text-xs text-muted-foreground" role="status">
          <Spinner aria-hidden="true" />
          <span>正在读取实体告警报告…</span>
        </div>
        <div v-else-if="error && !reportItems.length" class="flex min-h-40 flex-col items-center justify-center gap-1 p-6 text-center" role="status">
          <strong class="text-sm font-medium text-foreground">告警报告读取失败</strong>
          <span class="text-xs text-muted-foreground">请重试读取。</span>
        </div>
        <Empty v-else-if="!reportItems.length" class="min-h-40 gap-1 p-6 md:p-6" role="status">
          <AppIcon name="file" :size="20" tone="muted" />
          <strong class="text-sm font-medium text-foreground">暂无实体告警报告</strong>
          <span v-if="reportEnabled" class="text-xs text-muted-foreground">发现新的告警后将自动生成 PDF 报告。</span>
        </Empty>

        <div v-else class="report-table-wrap overflow-x-auto">
          <AppReportTable
            :columns="reportTableColumns"
            :items="reportItems"
            :total="reportSummary.total"
            :page="reportPage"
            :page-size="alarmPageSize"
            :row-key="item => item.report_id"
            aria-label="实体告警报告"
            :loading="loading"
            @page="changeReportPage"
          >
            <template #c0="{ row: item }">
              <span class="inline-flex items-center gap-2 font-medium text-foreground">
                <AppIcon name="file" :size="15" tone="red" />
                {{ reportName(item) }}
              </span>
            </template>
            <template #c6="{ row }">{{ formatDeviceDisplay(row.machine_no) }}</template>
            <template #c1="{ row: item }">{{ item.incident_ids.length }} 项</template>
            <template #c2="{ row: item }">
              <span class="font-mono text-xs text-muted-foreground tabular-nums">{{ formatChineseDateTime(item.created_at) }}</span>
            </template>
            <template #c3="{ row: item }">
              <span class="font-mono text-xs text-muted-foreground tabular-nums">{{ formatBytes(item.file_size) }}</span>
            </template>
            <template #c4="{ row: item }">
              <span
                class="inline-flex items-center gap-1.5 text-xs font-medium"
                :style="{ color: item.status === 'completed' ? 'var(--home-ok-text)' : item.status === 'failed' ? 'var(--home-err-text)' : 'var(--home-weld-text)' }"
              >
                <i
                  class="size-1.5 rounded-full"
                  :style="{ background: item.status === 'completed' ? 'var(--home-ok)' : item.status === 'failed' ? 'var(--home-err)' : 'var(--home-weld)' }"
                  aria-hidden="true"
                />
                {{ reportStatusLabels[item.status] || item.status }}
              </span>
              <span v-if="item.status === 'failed' && item.error_message" class="text-xs text-muted-foreground"> · {{ item.error_message }}</span>
            </template>
            <template #c5="{ row: item }">
              <div v-if="item.status === 'completed'" class="inline-flex items-center gap-3 text-xs">
                <a v-if="item.view_url" :href="item.view_url" target="_blank" rel="noopener" class="font-medium underline-offset-4 hover:underline" style="color: var(--home-cut-text)">预览</a>
                <a v-if="item.download_url" :href="item.download_url" class="font-medium text-foreground/80 underline-offset-4 hover:text-foreground hover:underline">下载</a>
                <ConfirmDelete action="删除报告" :disabled="loading || deletingReport" @confirm="() => removeReport(item)">
                  <template #trigger>
                    <button
                      type="button"
                      data-slot="delete-report"
                      class="cursor-pointer border-0 bg-transparent p-0 font-medium underline-offset-4 hover:underline disabled:opacity-50"
                      style="color: var(--home-err-text)"
                      :disabled="loading"
                      :aria-label="`删除报告 ${reportName(item)}`"
                    >
                      删除
                    </button>
                  </template>
                  确认删除“{{ reportName(item) }}”？报告文件和分析将被删除，告警事件会保留。
                </ConfirmDelete>
              </div>
              <span v-else class="text-muted-foreground">—</span>
            </template>
          </AppReportTable>
        </div>
      </Card>
    </section>
  </div>
</template>

<style scoped>
.alarm-page {
  --tab-chip-bg: light-dark(rgb(0 0 0 / .055), rgb(255 255 255 / .08));
}
.split-card,
.report-card {
  box-shadow: var(--surface-shadow);
}
.view-tab {
  position: relative;
  color: var(--muted-foreground);
  transition: color 140ms ease;
}
.view-tab:hover {
  color: var(--foreground);
}
.view-tab[aria-selected="true"] {
  color: var(--foreground);
  font-weight: 600;
}
.view-tab[aria-selected="true"]::after {
  content: "";
  position: absolute;
  inset-inline: 0;
  bottom: -1px;
  height: 1.5px;
  border-radius: 999px;
  background: var(--foreground);
}
.severity-track {
  background: light-dark(rgb(0 0 0 / .045), rgb(255 255 255 / .06));
}
.severity-pill {
  color: var(--muted-foreground);
}
.severity-pill:hover {
  color: var(--foreground);
}
.severity-pill[aria-pressed="true"] {
  background: light-dark(var(--card), rgb(255 255 255 / .12));
  color: var(--foreground);
  font-weight: 500;
  box-shadow: inset 0 1px light-dark(transparent, rgb(255 255 255 / .06)), 0 1px 2px light-dark(rgb(0 0 0 / .08), rgb(0 0 0 / .35));
}
.alarm-status-filter[aria-pressed="true"] {
  background: var(--home-err-soft);
  color: var(--home-err-text);
  border-color: color-mix(in srgb, var(--home-err) 38%, transparent);
}
.group-heading {
  background: light-dark(#f9f9fa, #171719);
  border-bottom: 1px solid var(--surface-edge);
}
.inc-row {
  transition: background-color 120ms ease;
}
.inc-row:hover {
  background: light-dark(rgb(0 0 0 / .03), rgb(255 255 255 / .04));
}
.inc-row[aria-current="true"] {
  background: light-dark(#f4f4f6, #242429);
}
.inc-bar {
  width: 3px;
  border-radius: 999px;
  align-self: stretch;
  margin-block: 3px;
  flex-shrink: 0;
}
.report-table-wrap :deep([data-slot="table-container"]) {
  border: 0;
  border-radius: 0;
}
.report-table-wrap :deep(.app-report-pagination) {
  padding: var(--space-3) var(--space-5);
  border-top: 1px solid var(--surface-edge);
}
@container admin-main (min-width: 1520px) {
  .split-card {
    min-height: clamp(460px, 33cqi, 580px);
  }
  .split-card .inc-row {
    padding: 15px 24px;
  }
  .split-card aside > div {
    padding: 24px 28px;
  }
  .split-card aside h2.text-xl {
    font-size: clamp(20px, 1.4cqi, 24px);
  }
}
</style>
