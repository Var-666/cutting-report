<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import type { ReportCreateRequest, ReportDefinition, ReportJob, ReportJobState } from '../types/reports'

import { toError } from '../utils/errors'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ReportForm from '../components/ReportForm.vue'
import ReportJobStatus from '../components/ReportJobStatus.vue'
import ReportTable from '../components/ReportTable.vue'
import ManagementPageHero from '../components/ManagementPageHero.vue'
import { createReport, getReportStatus, listProjects, listReports, listShips } from '../api/cutting.ts'
import { listPublishedDefinitions } from '../api/designer.ts'
import { createReportKey } from '../api/reportExport.ts'
import { getDeviceId } from '../api/deviceContext.ts'
import { mergeOwnedQuery, queryPositiveInteger, sameRouteQuery } from '../utils/reportRouteState.ts'

const props = defineProps({
  historyOnly: Boolean,
  fixedReportType: { type: String, default: '' },
  title: { type: String, default: '报表生成与历史' },
})

const route = useRoute()
const router = useRouter()
const currentJob = ref<ReportJobState | null>(null)
const history = ref<ReportJob[]>([])
const projects = ref<string[]>([])
const ships = ref<string[]>([])
const projectsLoading = ref(false)
const shipsLoading = ref(false)
let projectsController: AbortController | null = null
let shipsController: AbortController | null = null
let optionsDate = ''
let optionsDisposed = false
const areOptionsDisposed = () => optionsDisposed
const customDefinitions = ref<ReportDefinition[]>([])
const generating = ref(false)
const loadingHistory = ref(false)
const error = ref('')
const historyPage = ref(1)
const pageSize = 10
const historyTotal = ref(0)
const historyTotalPages = computed(() => Math.max(1, Math.ceil(historyTotal.value / pageSize)))
let pollTimer: number | null = null
let pollController: AbortController | null = null
let pollSequence = 0
let historyController: AbortController | null = null
let historySequence = 0
let pageActive = false
const isPageActive = () => pageActive
let routeStateReady = false
let awaitingCreate: { payload: string; deviceId: string; key: string } | undefined
const pollRetryMessage = '暂时无法读取任务进度，正在重新连接。也可刷新历史查看。'

const routeQueryKeys = ['page', 'page_size']

async function syncHistoryRouteState() {
  const query = mergeOwnedQuery(route.query, routeQueryKeys, {
    page: historyPage.value === 1 ? '' : historyPage.value,
  })
  if (sameRouteQuery(query, route.query)) return
  await router.push({ query })
}

function stopPolling() {
  window.clearTimeout(pollTimer ?? undefined)
  pollTimer = null
  pollSequence += 1
  pollController?.abort()
  pollController = null
}

async function loadHistory(page = historyPage.value, force = false, { syncRoute = false } = {}) {
  if (!isPageActive()) return
  historyController?.abort()
  const controller = new AbortController()
  const sequence = ++historySequence
  historyController = controller
  loadingHistory.value = true
  try {
    const data = await listReports({ page, pageSize, force, signal: controller.signal })
    if (!isPageActive() || controller.signal.aborted || sequence !== historySequence) return
    history.value = data.items
    historyPage.value = data.page
    historyTotal.value = data.total
    if (syncRoute) await syncHistoryRouteState()
  } catch (caught) {
    const exception = toError(caught)
    if (exception.name !== 'AbortError' && isPageActive() && sequence === historySequence) {
      error.value = exception.message
    }
  } finally {
    if (sequence === historySequence) {
      historyController = null
      loadingHistory.value = false
    }
  }
}

function changeHistoryPage(page: number) {
  const target = Math.min(Math.max(Number(page), 1), historyTotalPages.value)
  if (target !== historyPage.value) loadHistory(target, false, { syncRoute: true }).catch(reportAsyncError)
}

async function loadProjects(reportDate: string) {
  projectsController?.abort()
  const controller = new AbortController()
  projectsController = controller
  optionsDate = reportDate
  projects.value = []
  projectsLoading.value = Boolean(reportDate)
  error.value = ''
  const shipsRequest = loadShips({ reportDate, projectCode: '' })
  try {
    if (!reportDate || areOptionsDisposed()) return
    const data = await listProjects(reportDate, { signal: controller.signal })
    if (!areOptionsDisposed() && !controller.signal.aborted && projectsController === controller) projects.value = data.items
  } catch (caught) {
    const exception = toError(caught)
    if (!areOptionsDisposed() && !controller.signal.aborted && projectsController === controller && exception.name !== 'AbortError') error.value = exception.message
  } finally {
    if (projectsController === controller) { projectsLoading.value = false; projectsController = null }
  }
  await shipsRequest
}

async function loadShips({ reportDate, projectCode }: { reportDate: string; projectCode: string }) {
  if (reportDate !== optionsDate || areOptionsDisposed()) return
  shipsController?.abort()
  const controller = new AbortController()
  shipsController = controller
  ships.value = []
  shipsLoading.value = Boolean(reportDate)
  error.value = ''
  try {
    if (!reportDate) return
    const data = await listShips(reportDate, projectCode, { signal: controller.signal })
    if (!areOptionsDisposed() && !controller.signal.aborted && shipsController === controller) ships.value = data.items
  } catch (caught) {
    const exception = toError(caught)
    if (!areOptionsDisposed() && !controller.signal.aborted && shipsController === controller && exception.name !== 'AbortError') error.value = exception.message
  } finally {
    if (shipsController === controller) { shipsLoading.value = false; shipsController = null }
  }
}

async function loadCustomDefinitions() {
  try {
    customDefinitions.value = (await listPublishedDefinitions()).items
  } catch (caught) {
    const exception = toError(caught)
    error.value = exception.message
  }
}

async function generate(form: ReportCreateRequest) {
  if (generating.value || !isPageActive()) return
  stopPolling()
  error.value = ''
  generating.value = true
  const deviceId = getDeviceId()
  const payload = JSON.stringify(form)
  if (awaitingCreate?.payload !== payload || awaitingCreate.deviceId !== deviceId) {
    awaitingCreate = { payload, deviceId, key: createReportKey() }
  }
  try {
    const created = await createReport(form, { deviceId, idempotencyKey: awaitingCreate.key })
    awaitingCreate = undefined
    if (!isPageActive() || getDeviceId() !== deviceId) return
    currentJob.value = created
    globalThis.window.$message?.success('报表生成任务已提交')
    await router.replace({ query: { ...route.query, job: currentJob.value.report_id } })
    await pollStatus(currentJob.value.report_id)
  } catch (caught) {
    const exception = toError(caught)
    if (!isPageActive() || getDeviceId() !== deviceId) return
    const status = (exception as { status?: number }).status
    if (status && status < 500 && status !== 408 && status !== 429) awaitingCreate = undefined
    error.value = awaitingCreate ? `${exception.message}。可刷新历史或再次提交相同条件确认创建结果。` : exception.message
    if (awaitingCreate) loadHistory(1, true).catch(reportAsyncError)
    generating.value = false
  }
}

async function pollStatus(reportId: string) {
  if (!isPageActive()) return
  window.clearTimeout(pollTimer ?? undefined)
  pollTimer = null
  pollController?.abort()
  const controller = new AbortController()
  const sequence = ++pollSequence
  pollController = controller
  try {
    const job = await getReportStatus(reportId, { signal: controller.signal })
    if (!isPageActive() || controller.signal.aborted || sequence !== pollSequence) return
    currentJob.value = job
    if (error.value === pollRetryMessage) error.value = ''
    const terminal = ['completed', 'failed'].includes(job.status)
    if (terminal) {
      generating.value = false
      await loadHistory(1, true, { syncRoute: true })
      return
    }
    generating.value = true
    if (isPageActive() && sequence === pollSequence) {
      pollTimer = window.setTimeout(() => pollStatus(reportId), 1000)
    }
  } catch (caught) {
    const exception = toError(caught)
    if (exception.name !== 'AbortError' && isPageActive() && sequence === pollSequence) {
      const status = (exception as { status?: number }).status
      const transient = !status || status >= 500 || status === 408 || status === 429
      error.value = transient ? pollRetryMessage : exception.message
      if (transient) pollTimer = window.setTimeout(() => pollStatus(reportId), 5000)
      generating.value = false
    }
  } finally {
    if (sequence === pollSequence) pollController = null
  }
}

watch(
  () => route.query.job,
  (reportId) => {
    if (!reportId && currentJob.value) {
      stopPolling()
      currentJob.value = null
      generating.value = false
      if (error.value === pollRetryMessage) error.value = ''
      return
    }
    if (typeof reportId === 'string' && reportId && reportId !== currentJob.value?.report_id) {
      stopPolling()
      pollStatus(reportId).catch(reportAsyncError)
    }
  },
)
watch(
  () => route.query.page,
  async () => {
    const center = props.historyOnly ? 'welding-report-history' : 'report-center'
    if (!isPageActive() || !routeStateReady || route.name !== center) return
    const requested = queryPositiveInteger(route.query.page)
    if (requested !== historyPage.value) await loadHistory(requested)
  },
)

onMounted(async () => {
  pageActive = true
  await Promise.all([
    loadHistory(queryPositiveInteger(route.query.page)),
    props.historyOnly ? undefined : loadCustomDefinitions(),
  ])
  routeStateReady = true
  if (isPageActive() && typeof route.query.job === 'string' && route.query.job) {
    await pollStatus(route.query.job)
  }
})
onBeforeUnmount(() => {
  pageActive = false
  optionsDisposed = true
  projectsController?.abort()
  shipsController?.abort()
  stopPolling()
  historySequence += 1
  historyController?.abort()
  historyController = null
  loadingHistory.value = false
})
</script>

<template>
  <div class="management-page report-center-page">
    <ManagementPageHero :title="title" />

  <section v-if="!historyOnly" class="panel form-panel">
    <div class="panel-title">
      <div><h2>报表条件</h2></div>
    </div>
    <ReportForm
      :loading="generating"
      :projects="projects"
      :projects-loading="projectsLoading"
      :ships-loading="shipsLoading"
      :ships="ships"
      :custom-definitions="customDefinitions"
      :initial-report-type="fixedReportType || 'leadership'"
      :locked-report-type="Boolean(fixedReportType)"
      @submit="generate"
      @date-change="loadProjects"
      @project-change="loadShips"
    />
  </section>

  <div v-if="error" class="global-error" role="alert"><strong>操作提示</strong><span>{{ error }}</span><NButton attr-type="button" @click="error = ''">关闭</NButton></div>
  <ReportJobStatus :job="currentJob" />

  <section class="panel history-panel">
    <div class="panel-title"><div><h2>最近生成报告</h2></div><NButton class="text-button" :disabled="loadingHistory" @click="loadHistory(historyPage, true)">刷新列表</NButton></div>
    <ReportTable
      :items="history"
      :loading="loadingHistory"
      :page="historyPage"
      :total="historyTotal"
      @page-change="changeHistoryPage"
    />
  </section>
  </div>
</template>
