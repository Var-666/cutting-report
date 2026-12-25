<script setup lang="ts">
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '@/components/ui/accordion'
import { Item, ItemContent } from '@/components/ui/item'
import { createReusableTemplate } from '@vueuse/core'
import { Toggle } from '@/components/ui/toggle'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AppPagination from '@/components/common/AppPagination.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import RefreshButton from '@/components/common/RefreshButton.vue'
import { computed, nextTick, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Sparkles } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Empty, EmptyDescription, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { FieldError } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import { Switch } from '@/components/ui/switch'
import AlarmDurationRuler from '@/components/alarms/AlarmDurationRuler.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { alarmPageSize } from '../api/alarms'
import type { AlarmCenterIncident, AlarmCenterReport, AlarmFinding } from '../api/generated/types.gen'
import { useAlarmCenter } from '../composables/useAlarmCenter'
import type { AlarmIncident, AlarmReport } from '../types/alarms'
import { alarmConfidencePercent } from '../utils/alarmAnalysis.ts'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { formatDeviceDisplay } from '../utils/deviceDisplay.ts'

const viewBar = ref<HTMLElement>()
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
const [DefineFinding, Finding] = createReusableTemplate<{ finding: AlarmFinding; index: number }>({ inheritAttrs: false })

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

const incidentGroups = computed(() => [
  { name: '待处理', open: true, items: openIncidents.value },
  { name: '已恢复', open: false, items: closedIncidents.value },
].filter(group => group.items.length))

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
  viewBar.value?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.focus()
  return true
}

const hasActiveFilter = computed(() => onlyOpen.value || activeSeverity.value !== 'all')

const reportTableColumns = [
  { key: 'c0', title: '报告名称', min: 240, max: 368, grow: 2, align: 'left', fixed: 'left' },
  { key: 'c6', title: '设备名称', ...columnWidths.name, align: 'left' },
  { key: 'c1', title: '关联事件', ...columnWidths.metric, align: 'left' },
  { key: 'c2', title: '生成时间', ...columnWidths.timestamp, align: 'left' },
  { key: 'c3', title: '文件大小', ...columnWidths.metric, align: 'right' },
  { key: 'c4', title: '状态', ...columnWidths.status, align: 'left' },
  { key: 'c5', title: '操作', min: 164, max: 164, grow: 0, align: 'right', fixed: 'right' },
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

      <RefreshButton label="刷新数据" :loading="loading" @click="loadData()" />
    </header>

    <!-- Honest blind-spot / error banners (never hide missing coverage) -->
    <FeedbackAlert v-if="error || failedMachines.length" severity="error" class="items-center rounded-xl border-0 bg-(--home-err-soft) py-2.5">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-(--home-err-text)">
        <span v-if="error"><strong>告警数据读取失败</strong> · {{ error }}{{ monitors.length ? '（当前显示上次成功读取的数据）' : '（当前状态未知）' }}</span>
        <span v-else>{{ failedMachines.join('、') }} 监控读取失败，以下统计仅包含读取成功的设备。</span>
        <Button size="xs" variant="outline" class="bg-card" @click="loadData()">重试</Button>
      </div>
    </FeedbackAlert>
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

    <!-- 事件与报告 -->
    <Tabs as="section" v-model="activeView" activation-mode="manual" class="grid min-w-0 gap-4">
      <div ref="viewBar" class="flex flex-wrap items-center justify-between gap-3 border-b pb-2" style="border-color: var(--surface-edge)">
        <TabsList aria-label="告警中心视图">
          <TabsTrigger value="triage" data-slot="view-tab">
            <span>事件排查</span>
            <span class="rounded px-1.5 py-0.5 text-xs font-medium tabular-nums text-muted-foreground" style="background: var(--tab-chip-bg)">
              {{ incidentSummary.all_total }}
            </span>
          </TabsTrigger>
          <TabsTrigger value="reports" data-slot="view-tab">
            <span>报告档案</span>
            <span class="rounded px-1.5 py-0.5 text-xs font-medium tabular-nums text-muted-foreground" style="background: var(--tab-chip-bg)">
              {{ reportSummary.total }}
            </span>
          </TabsTrigger>
        </TabsList>

        <div v-if="activeView === 'triage'" class="flex flex-wrap items-center gap-2">
          <ToggleGroup type="single" :model-value="activeSeverity" size="sm" :spacing="1" class="flex-wrap" aria-label="按告警级别筛选">
            <ToggleGroupItem :value="opt.value" data-slot="severity-pill" v-for="opt in severityOptions" :key="opt.value" :disabled="loading" @click="selectSeverity(opt.value)">{{ opt.label }}<span v-if="opt.count > 0 && opt.value !== 'all'" class="ml-1 tabular-nums opacity-65">{{ opt.count }}</span></ToggleGroupItem>
          </ToggleGroup>

          <Toggle
            size="sm"
            variant="outline"
            class="alarm-status-filter gap-1.5 rounded-lg border-border bg-card px-2.5 text-xs shadow-none dark:bg-input/30 dark:hover:bg-input/50"
            :model-value="onlyOpen"
            :disabled="loading"
            @update:model-value="toggleOpenFilter"
          >
            <i class="size-1.5 rounded-full" style="background: var(--home-err)" aria-hidden="true" />
            当前异常（{{ openCount }}）
          </Toggle>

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
      <TabsContent value="triage" as-child>
        <Card class="split-card grid min-w-0 grid-cols-1 gap-0 overflow-hidden rounded-[var(--surface-radius)] p-0 lg:grid-cols-12">
          <div class="alarm-list flex min-w-0 flex-col border-b lg:col-span-7 lg:border-b-0 lg:border-r" style="border-color: var(--surface-edge)">
            <div v-if="loading && !incidents.length" class="flex min-h-48 flex-col items-center justify-center gap-2 p-6 text-xs text-muted-foreground" role="status">
              <Spinner aria-hidden="true" />
              <span>正在读取告警事件…</span>
            </div>
            <Empty v-else-if="error && !incidents.length" class="min-h-48 flex-none gap-1 md:p-6" role="status">
              <EmptyTitle class="text-sm text-foreground">告警事件读取失败</EmptyTitle>
              <EmptyDescription class="text-xs">当前告警状态未知，请重试读取。</EmptyDescription>
            </Empty>
            <Empty v-else-if="!mappedIncidents.length" class="min-h-48 gap-1 p-6 md:p-6" role="status">
              <EmptyMedia class="mb-0 size-9 rounded-full bg-(--home-cut-soft) text-(--home-ok-text)">
                <AppIcon name="check" :size="18" tone="current" />
              </EmptyMedia>
              <EmptyTitle class="text-sm text-foreground">当前筛选下暂无告警</EmptyTitle>
              <EmptyDescription class="text-xs">{{ hasActiveFilter ? '可清除筛选查看全部记录' : '设备运行状态见页头' }}</EmptyDescription>
            </Empty>

            <div v-else class="incident-groups flex-1" role="group" aria-label="切割机告警事件">
              <div class="inc-head items-center">
                <span aria-hidden="true" />
                <span>告警名称</span>
                <span>告警编号</span>
                <span>机床</span>
                <span>发生时间</span>
                <span class="text-center">级别/状态</span>
                <span class="text-right">持续时长</span>
              </div>
              <template v-for="(group, index) in incidentGroups" :key="group.name">
                <div
                  class="group-heading px-5 py-2 text-xs font-medium"
                  :class="{ 'border-t': index > 0 }"
                  :style="{ color: group.open ? 'var(--home-err-text)' : 'var(--muted-foreground)', borderColor: 'var(--surface-edge)' }"
                >
                  {{ group.name }} · {{ group.items.length }}
                </div>
                <ul :aria-label="group.name">
                  <li v-for="item in group.items" :key="item.incident_id" class="border-b last:border-b-0">
                    <Button variant="ghost"
                      type="button"
                      data-slot="incident-row"
                      :aria-current="selectedId === item.incident_id ? 'true' : undefined"
                      class="inc-row h-auto w-full items-center rounded-none text-left font-normal text-muted-foreground"
                      @click="selectedId = item.incident_id"
                    >
                      <span class="inc-bar" :style="{ background: group.open ? severityTone(item.severity).dot : 'transparent' }" aria-hidden="true" />
                      <span
                        class="alarm-name truncate text-foreground"
                        :class="group.open ? 'font-semibold' : 'font-medium'"
                        :title="item.alarm_desc || undefined"
                      >{{ item.alarm_desc || '--' }}</span>
                      <span class="truncate" :title="item.alarm_code || item.alarm_type || undefined">
                        {{ item.alarm_code || item.alarm_type || '--' }}
                      </span>
                      <span class="truncate" :title="formatDeviceDisplay(item.machine_no)">
                        {{ formatDeviceDisplay(item.machine_no) || '--' }}
                      </span>
                      <time :title="formatChineseDateTime(item.first_start_time)">{{ shortTime(item.first_start_time) }}</time>
                      <span class="text-center">{{ group.open ? severityLabels[item.severity] || item.severity : '已恢复' }}</span>
                      <span class="text-right font-medium" :style="{ color: group.open ? severityTone(item.severity).text : undefined }">
                        {{ durationLabel(item) }}
                      </span>
                    </Button>
                  </li>
                </ul>
              </template>
            </div>

            <footer class="flex items-center justify-between border-t px-5 py-2.5 text-xs text-muted-foreground" style="border-color: var(--surface-edge)">
              <span class="tabular-nums">共 {{ incidentSummary.total }} 条</span>
              <AppPagination compact :page="incidentPage" :page-size="alarmPageSize" :total="incidentSummary.total" :disabled="loading" @page="changeIncidentPage" />
            </footer>
          </div>

          <!-- Right Panel: Open Editorial Selected Details + Hairline-Separated Latest AI Analysis -->
          <aside class="flex min-w-0 flex-col lg:col-span-5" aria-label="事件详情与AI分析">
            <!-- Selected Incident Details -->
            <div class="space-y-4 p-5 sm:p-6">
              <Empty v-if="!selectedIncident" class="px-0 py-10 md:px-0 md:py-10">
                <EmptyDescription class="text-xs">选择左侧事件查看详情</EmptyDescription>
              </Empty>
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
                <Button variant="link" size="sm"
                  v-else-if="latestAiReport && aiLinkedVisibleId"
                  type="button"
                  data-slot="locate-ai"
                  class="h-auto p-0 text-foreground/80 hover:text-foreground"
                  @click="selectedId = aiLinkedVisibleId"
                >
                  定位关联事件 ↗
                </Button>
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
              <EmptyDescription v-else-if="error && !latestAiReport" class="py-4 text-xs" role="status">
                模型分析读取失败，请重试。
              </EmptyDescription>
              <template v-else-if="latestAiAnalysis && latestAiReport">
                <p class="text-xs text-muted-foreground">
                  {{ formatDeviceDisplay(latestAiReport.machine_no) }} · <span class="font-mono">{{ shortTime(latestAiReport.completed_at || latestAiReport.created_at) }}</span>
                </p>
                <p class="analysis-copy">{{ alarmText(latestAiAnalysis.summary) }}</p>

                <DefineFinding v-slot="{ finding, index }">
                  <Item class="border-0 p-0">
                    <ItemContent class="min-w-0">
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
                    </ItemContent>
                  </Item>
                </DefineFinding>
                <div v-if="latestAiAnalysis.findings.length" class="space-y-2.5 pt-1">
                  <Finding v-for="(finding, index) in latestAiAnalysis.findings.slice(0, 2)"
                    :key="`${finding.title}-${index}`" :finding="finding" :index="index" />
                </div>
                <Accordion type="single" collapsible :model-value="expandedAnalysis ? 'details' : ''"
                  @update:model-value="expandedAnalysis = $event === 'details'">
                  <AccordionItem value="details">
                    <AccordionContent class="space-y-2.5 pb-0">
                      <Finding v-for="(finding, index) in latestAiAnalysis.findings.slice(2)"
                        :key="`${finding.title}-${index}`" :finding="finding" :index="index + 2" />
                      <div v-if="latestAiAnalysis.actions.length" class="space-y-2 pt-2">
                        <div
                          v-for="(action, index) in latestAiAnalysis.actions"
                          :key="`${action.priority}-${index}`"
                          class="analysis-copy"
                        >
                          <span class="mr-1.5 font-semibold text-foreground">{{ priorityLabel(action.priority) }}</span>
                          {{ alarmText(action.action) }}
                        </div>
                      </div>
                    </AccordionContent>
                    <div class="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs">
                      <AccordionTrigger v-if="latestAiAnalysis.findings.length > 2 || latestAiAnalysis.actions.length"
                        data-slot="toggle-ai" class="items-center gap-1 py-0 text-xs text-muted-foreground hover:text-foreground">
                        {{ expandedAnalysis ? '收起' : `展开详情（${latestAiAnalysis.findings.length} 项发现）` }}
                      </AccordionTrigger>
                      <span class="text-muted-foreground" title="模型结论仅用于辅助排查，安全处置以现场规程和授权人员判断为准。">
                        模型结论仅辅助排查，以现场规程为准
                      </span>
                    </div>
                  </AccordionItem>
                </Accordion>
              </template>
              <EmptyDescription v-else class="py-4 text-xs" role="status">
                {{ shown?.generating ? '新的告警报告正在生成，完成后将在此展示。' : reportEnabled === false ? '自动生成已暂停，暂无新的模型分析。' : '暂无可展示的模型分析。' }}
              </EmptyDescription>
            </div>
          </aside>
        </Card>
      </TabsContent>

      <!-- VIEW 2: Clean PDF Report Archive -->
      <TabsContent value="reports" as-child>
        <Card class="report-card min-w-0 gap-0 overflow-hidden rounded-[var(--surface-radius)] p-0" aria-label="实体告警报告">
          <header class="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3.5" style="border-color: var(--surface-edge)">
            <div class="flex items-baseline gap-2.5">
              <h2 class="text-sm font-semibold text-foreground">实体告警报告</h2>
              <span class="text-xs text-muted-foreground tabular-nums">共 {{ reportSummary.total }} 份</span>
            </div>

            <div class="flex flex-wrap items-center gap-2.5 text-xs text-muted-foreground">
              <FieldError v-if="reportConfigError" class="text-xs text-(--home-err-text)">{{ reportConfigError }}</FieldError>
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

          <FeedbackAlert v-if="deleteError" severity="error" class="rounded-none border-0 border-b border-(--surface-edge) px-5 py-2.5">
            <span class="text-xs text-(--home-err-text)">删除报告失败，{{ deleteError }}</span>
          </FeedbackAlert>

          <div v-if="loading && !reportItems.length" class="flex min-h-40 items-center justify-center gap-2 p-6 text-xs text-muted-foreground" role="status">
            <Spinner aria-hidden="true" />
            <span>正在读取实体告警报告…</span>
          </div>
          <Empty v-else-if="error && !reportItems.length" class="min-h-40 flex-none gap-1 md:p-6" role="status">
            <EmptyTitle class="text-sm text-foreground">告警报告读取失败</EmptyTitle>
            <EmptyDescription class="text-xs">请重试读取。</EmptyDescription>
          </Empty>
          <Empty v-else-if="!reportItems.length" class="min-h-40 gap-1 p-6 md:p-6" role="status">
            <EmptyMedia class="mb-0"><AppIcon name="file" :size="20" tone="muted" /></EmptyMedia>
            <EmptyTitle class="text-sm text-foreground">暂无实体告警报告</EmptyTitle>
            <EmptyDescription v-if="reportEnabled" class="text-xs">发现新的告警后将自动生成 PDF 报告。</EmptyDescription>
          </Empty>

          <div v-else class="report-table-wrap min-w-0">
            <AppReportTable table-id="alarm-reports"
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
                <Badge as="span" variant="outline"
                  class="gap-1.5 border-0 p-0 align-middle"
                  :style="{ color: item.status === 'completed' ? 'var(--home-ok-text)' : item.status === 'failed' ? 'var(--home-err-text)' : 'var(--home-weld-text)' }"
                >
                  <i
                    class="size-1.5 rounded-full"
                    :style="{ background: item.status === 'completed' ? 'var(--home-ok)' : item.status === 'failed' ? 'var(--home-err)' : 'var(--home-weld)' }"
                    aria-hidden="true"
                  />
                  {{ reportStatusLabels[item.status] || item.status }}
                </Badge>
                <span v-if="item.status === 'failed' && item.error_message" class="text-xs text-muted-foreground"> · {{ item.error_message }}</span>
              </template>
              <template #c5="{ row: item }">
                <div v-if="item.status === 'completed'" class="inline-flex items-center gap-3 text-xs">
                  <a v-if="item.view_url" :href="item.view_url" target="_blank" rel="noopener" class="font-medium underline-offset-4 hover:underline" style="color: var(--home-cut-text)">预览</a>
                  <a v-if="item.download_url" :href="item.download_url" class="font-medium text-foreground/80 underline-offset-4 hover:text-foreground hover:underline">下载</a>
                  <ConfirmDelete action="删除报告" :disabled="loading || deletingReport" @confirm="() => removeReport(item)">
                    <template #trigger>
                      <Button variant="link" size="xs"
                        type="button"
                        data-slot="delete-report"
                        class="h-auto p-0"
                        style="color: var(--home-err-text)"
                        :disabled="loading || deletingReport"
                        :aria-label="`删除报告 ${reportName(item)}`"
                      >
                        删除
                      </Button>
                    </template>
                    确认删除“{{ reportName(item) }}”？报告文件和分析将被删除，告警事件会保留。
                  </ConfirmDelete>
                </div>
                <span v-else class="text-muted-foreground">—</span>
              </template>
            </AppReportTable>
          </div>
        </Card>
      </TabsContent>
    </Tabs>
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
.alarm-status-filter[aria-pressed="true"] {
  background: var(--home-err-soft);
  color: var(--home-err-text);
  border-color: color-mix(in srgb, var(--home-err) 38%, transparent);
}
.group-heading {
  background: var(--surface-subtle);
  border-bottom: 1px solid var(--surface-edge);
}
.incident-groups {
  container-type: inline-size;
  overflow-x: auto;
}
.inc-head, .inc-row {
  display: grid;
  grid-template-columns: 3px minmax(100px, 1.65fr) minmax(84px, 1fr) minmax(82px, 1.12fr) minmax(82px, 1fr) minmax(58px, .7fr) minmax(98px, 1fr);
  gap: clamp(7px, 1.25cqi, 18px);
  min-width: 580px;
  padding: 12px clamp(12px, 2.5cqi, 24px);
  border-color: var(--surface-edge);
  font-size: clamp(12px, 1.6cqi, 14px);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  transition: background-color 120ms ease;
}
.inc-head {
  background: var(--rs-tfoot);
  color: var(--rs-fg-2);
  padding-block: 9px;
  border-bottom: 1px solid var(--surface-edge);
  font-weight: 600;
}
.alarm-name { font-size: clamp(13px, 1.72cqi, 15px); }
.inc-row:focus-visible { outline: 2px solid var(--ring); outline-offset: -2px; }
.inc-row:hover {
  background: light-dark(rgb(0 0 0 / .03), rgb(255 255 255 / .04));
}
.inc-row[aria-current="true"] {
  background: var(--surface-row-selected);
}
.inc-bar {
  width: 3px;
  border-radius: 999px;
  height: 18px;
}
.report-table-wrap :deep([data-slot="table-container"]) {
  border: 0;
  border-radius: 0;
}
.report-table-wrap :deep(.app-report-pagination) {
  padding: var(--space-3) var(--space-5);
  border-top: 1px solid var(--surface-edge);
}
@container admin-main (max-width: 1000px) {
  .split-card .alarm-list,
  .split-card aside { grid-column: 1 / -1; }
  .split-card .alarm-list { border-right: 0; border-bottom-width: 1px; }
}
@container admin-main (min-width: 1520px) {
  .split-card {
    min-height: clamp(460px, 33cqi, 580px);
  }
  .split-card aside > div {
    padding: 24px 28px;
  }
  .split-card aside h2.text-xl {
    font-size: clamp(20px, 1.4cqi, 24px);
  }
}
</style>
