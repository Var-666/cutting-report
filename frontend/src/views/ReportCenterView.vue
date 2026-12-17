<script setup lang="ts">
import { snapshotKey } from '../api/reportCache'
import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { reportAsyncError } from '../api/browserObservations.ts'

import type { ApiError } from '../types/api'
import type { ReportCreateRequest, ReportJob, ReportJobState } from '../types/reports'

import { toError } from '../utils/errors'
import { computed, onBeforeUnmount, onMounted, ref, watch, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ReportForm from '@/components/reports/ReportForm.vue'
import ReportJobStatus from '@/components/reports/ReportJobStatus.vue'
import ReportTable from '@/components/reports/ReportTable.vue'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import { createReport, getReportStatus, listProjects, reportHistorySource, listShips } from '../api/cutting.ts'
import { createReportKey } from '../api/reportExport.ts'
import { getDeviceId } from '../api/deviceContext.ts'
import { mergeOwnedQuery, queryPositiveInteger, sameRouteQuery } from '../utils/reportRouteState.ts'

const props = defineProps({
  historyOnly: Boolean,
})

const route = useRoute()
const router = useRouter()
const currentJob = ref<ReportJobState | null>(null)
const optionsDate = ref('')
const projectCode = ref('')
const line = getDeviceId()
const enabled = computed(() => Boolean(optionsDate.value))
const { data: ships, isFetching: shipsLoading, error: shipsError } = useQuery({
  queryKey: ['ships', line, optionsDate, projectCode],
  enabled,
  queryFn: ({ signal }) => listShips(optionsDate.value, projectCode.value, { signal }),
  select: data => data.items,
}, queryClient)
const { data: projects, isFetching: projectsLoading, error: projectsError } = useQuery({
  queryKey: ['projects', line, optionsDate],
  enabled,
  queryFn: ({ signal }) => listProjects(optionsDate.value, { signal }),
  select: data => data.items,
}, queryClient)
const generating = ref(false)
const error = ref('')
const pageSize = 10
const requested = ref(queryPositiveInteger(route.query.page))
const historySource = computed(() => reportHistorySource(requested.value, pageSize, line))
const { data: pageData, error: historyError, isFetching: loadingHistory, refetch } = useQuery({
  queryKey: computed(() => snapshotKey(historySource.value.key, line)),
  staleTime: historySource.value.ttl, gcTime: historySource.value.ttl * 2, shallow: true,
  queryFn: async ({ signal }) => {
    const { load, ttl } = historySource.value
    return { value: await load(signal), ttl }
  },
  select: data => data.value,
}, queryClient)
const shown = shallowRef(pageData.value)
const history = computed(() => shown.value?.items ?? [])
const historyPage = computed(() => shown.value?.page ?? 1)
const historyTotal = computed(() => shown.value?.total ?? 0)
const historyTotalPages = computed(() => Math.max(1, Math.ceil(historyTotal.value / pageSize)))
const jobId = ref('')
let pageActive = false
const isPageActive = () => pageActive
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

function transient({ status }: ApiError) {
  return !status || status >= 500 || status === 408 || status === 429
}
function terminal(job: ReportJob) { return ['completed', 'failed'].includes(job.status) }

const progress = useQuery<ReportJob, ApiError>({
  queryKey: ['report-progress', line, jobId],
  enabled: computed(() => !!jobId.value),
  queryFn: ({ signal }) => getReportStatus(jobId.value, { signal, deviceId: line }),
  refetchInterval: ({ state }) => {
    if (state.error) return transient(state.error) ? 5000 : false
    return state.data && terminal(state.data) ? false : 1000
  },
  refetchIntervalInBackground: true,
}, queryClient)
watch(progress.data, job => {
  if (!job || job.report_id !== jobId.value || !isPageActive()) return
  currentJob.value = job
  if (error.value === pollRetryMessage) error.value = ''
  generating.value = !terminal(job)
  if (!generating.value) return loadHistory(1, true, { syncRoute: true })
})
watch(progress.error, failure => {
  if (!failure || !isPageActive() || failure.name === 'AbortError') return
  error.value = transient(failure) ? pollRetryMessage : failure.message
  generating.value = false
})

let syncPage = false
watch(pageData, data => {
  if (!data) return
  shown.value = data
  if (syncPage) {
    syncPage = false
    return syncHistoryRouteState()
  }
})
watch(historyError, failure => { if (failure) error.value = failure.message })

async function loadHistory(page: number, force = false, { syncRoute = false } = {}) {
  if (!isPageActive()) return
  syncPage = syncRoute
  if (page === requested.value) await refetch()
  else {
    if (force) {
      const { key } = reportHistorySource(page, pageSize, line)
      await queryClient.invalidateQueries({ queryKey: snapshotKey(key, line), refetchType: 'none' })
    }
    requested.value = page
  }
}

function changeHistoryPage(page: number) {
  const target = Math.min(Math.max(Number(page), 1), historyTotalPages.value)
  if (target !== historyPage.value) loadHistory(target, false, { syncRoute: true }).catch(reportAsyncError)
}

watch([projectsError, shipsError], ([projects, ships]) => {
  const failure = projects ?? ships
  if (failure && failure.name !== 'AbortError') error.value = failure.message
})

function loadProjects(reportDate: string) {
  error.value = ''
  projectCode.value = ''
  optionsDate.value = reportDate
}

function loadShips(selection: { reportDate: string; projectCode: string }) {
  if (selection.reportDate !== optionsDate.value) return
  error.value = ''
  projectCode.value = selection.projectCode
}

async function generate(form: ReportCreateRequest) {
  if (generating.value || !isPageActive()) return
  jobId.value = ''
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
    jobId.value = currentJob.value.report_id
  } catch (caught) {
    const exception = toError(caught)
    if (!isPageActive() || getDeviceId() !== deviceId) return
    if (!transient(exception)) awaitingCreate = undefined
    error.value = awaitingCreate ? `${exception.message}。可刷新历史或再次提交相同条件确认创建结果。` : exception.message
    if (awaitingCreate) loadHistory(1, true).catch(reportAsyncError)
    generating.value = false
  }
}

watch(() => route.query.job, reportId => {
  if (!isPageActive()) return
  jobId.value = typeof reportId === 'string' ? reportId : ''
  if (!jobId.value) {
    currentJob.value = null
    generating.value = false
    if (error.value === pollRetryMessage) error.value = ''
  }
})
watch(() => route.query.page, page => {
  const center = props.historyOnly ? 'welding-report-history' : 'report-center'
  if (!isPageActive() || route.name !== center) return
  syncPage = false
  requested.value = queryPositiveInteger(page)
})
onMounted(() => {
  pageActive = true
  if (typeof route.query.job === 'string') jobId.value = route.query.job
})
onBeforeUnmount(() => { pageActive = false })
</script>

<template>
  <div class="management-page report-center-page">
    <ManagementPageHero :title="historyOnly ? '焊接报告历史' : '报表生成与历史'" />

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
