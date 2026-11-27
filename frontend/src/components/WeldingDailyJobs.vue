<script setup lang="ts">
import type { WeldingJobRow, WeldingPartRow, WeldingQuery, WeldingReport } from '../types/welding'
import { computed, onBeforeUnmount, shallowRef, watch } from 'vue'
import { NButton, NDrawer, NDrawerContent } from 'naive-ui'
import { reportAsyncError } from '../api/browserObservations'
import { REPORT_POLL_INTERVAL, REPORT_POLL_LIMIT, type ReportReadMode } from '../api/reportRequests'
import { getWeldingReport } from '../api/welding'
import { formatChineseDate } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import ReportDataStatus from './ReportDataStatus.vue'
import ReportFeedback from './ReportFeedback.vue'
import ReportPanelState from './ReportPanelState.vue'
import WeldingRecord from './WeldingRecord.vue'
import WeldingTable from './WeldingTable.vue'

const props = defineProps<{ query: WeldingQuery | null; lineId: string }>()
defineEmits<{ close: [] }>()
const report = shallowRef<WeldingReport<'jobs'> | null>(null)
const loading = shallowRef(false)
const error = shallowRef('')
const copyStatus = shallowRef('')
const selected = shallowRef<WeldingJobRow | null>(null)
const scope = computed(() => {
  const device = props.query?.device_no ?? ''
  return [
    device === '' ? '全部设备' : `设备 ${device}`,
    props.query?.project_no ? `项目 ${props.query.project_no}` : '全部项目',
  ].join(' · ')
})
let controller: AbortController | undefined
let pollTimer: ReturnType<typeof setTimeout> | undefined
let pollCount = 0
let requestedPage = 1

function cancel() {
  clearTimeout(pollTimer)
  controller?.abort()
}

async function load(page: number, mode: ReportReadMode = 'read') {
  const query = props.query
  if (!query) return
  cancel()
  if (mode !== 'poll') pollCount = 0
  const request = new AbortController()
  controller = request
  requestedPage = page
  loading.value = mode !== 'poll'
  error.value = ''
  try {
    const result = await getWeldingReport('jobs', { ...query, page }, request.signal, mode === 'refresh',
      { lineId: props.lineId, mode })
    if (request.signal.aborted) return
    report.value = result
    if (result.meta.report_data?.refreshing && pollCount < REPORT_POLL_LIMIT) {
      pollCount += 1
      pollTimer = setTimeout(() => { load(page, 'poll').catch(reportAsyncError) }, REPORT_POLL_INTERVAL)
    }
  } catch (cause) {
    if (!request.signal.aborted) error.value = toError(cause).message
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}

function openJob(row: WeldingJobRow | WeldingPartRow) {
  if ('weld_type_label' in row) selected.value = row
}

async function copy(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    copyStatus.value = '流水号已复制'
  } catch {
    copyStatus.value = '复制失败，请手动复制流水号。'
  }
}

watch(() => props.query, query => {
  cancel()
  report.value = null
  selected.value = null
  loading.value = false
  error.value = ''
  copyStatus.value = ''
  if (query) load(1).catch(reportAsyncError)
}, { immediate: true })
onBeforeUnmount(cancel)
</script>

<template>
  <NDrawer :show="Boolean(query)" width="min(1120px, 100vw)" aria-label="当日焊接作业明细" @update:show="value => { if (!value) $emit('close') }">
    <NDrawerContent v-if="query" :title="`${formatChineseDate(query.start)} 焊接作业明细`" closable>
      <template v-if="selected">
        <NButton text type="primary" class="daily-jobs-back" @click="selected = null">返回当日作业明细</NButton>
        <WeldingRecord kind="jobs" :row="selected" />
      </template>
      <template v-else>
        <div class="daily-jobs-scope">
          <span>{{ scope }}<template v-if="report"> · {{ report.total }} 条作业</template></span>
          <ReportDataStatus v-if="report" :meta="report.meta" :busy="loading" @refresh="load(report.query.page ?? 1, 'refresh')" />
        </div>
        <p v-if="copyStatus" role="status">{{ copyStatus }}</p>
        <ReportFeedback v-if="error" type="error" title="焊接作业明细读取失败" :message="error" action-label="重试" @action="load(requestedPage, 'reload')" />
        <ReportPanelState v-if="loading && !report" type="loading" title="正在读取当日焊接作业" />
        <template v-if="report">
          <WeldingTable kind="jobs" :items="report.items" :total="report.total" :page="report.query.page"
            :page-size="report.query.page_size" :loading="loading" @page="load" @detail="openJob" @copy="copy" />
          <p v-if="report.meta.quality.invalid_time_rows" class="daily-jobs-note">结束时间无效的记录标为异常候选，仅供核对，未计入当日统计。</p>
        </template>
      </template>
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.daily-jobs-scope { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:var(--space-2); margin-bottom:var(--space-3); }
.daily-jobs-note,.daily-jobs-scope { color:var(--text-color-2); font-size:var(--font-auxiliary); }
.daily-jobs-back { margin-bottom:var(--space-3); }
</style>
