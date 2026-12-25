<script setup lang="ts">
import StatusBadge from '@/components/common/StatusBadge.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import AppPagination from '@/components/common/AppPagination.vue'
import { computed, h, ref, shallowRef, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import AppSheet from '@/components/common/AppSheet.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { ReportColumn } from '@/types/reportTable'
import type { CuttingDispatch, CuttingProject } from '../../types/cutting'
import { formatChineseDateTime as formatTime } from '../../utils/dateDisplay'

const props = withDefaults(defineProps<{
  histories: CuttingDispatch[]
  historyTotal: number
  historyPage: number
  historyPageSize: number
  loading: boolean
  error?: string
  projectOptions: CuttingProject[]
  machineName: (ip: string) => string
  timezone?: string
}>(), { timezone: 'Asia/Shanghai' })
const emit = defineEmits<{ page: [page: number]; retry: []; retryTask: [task: CuttingDispatch] }>()
const view = ref<'all' | 'brief'>('all')
const visibility = computed<Record<string, boolean>>(() => {
  const full = view.value === 'all'
  return { segment: full, location: full, task: full, uuid: full }
})
const selectedId = ref<string>()
const detail = computed(() => props.histories.find(item => item.dispatch_id === selectedId.value))
const toolbar = ref<HTMLElement>()
const trigger = shallowRef<HTMLElement>()
watch(detail, item => {
  if (!item) selectedId.value = undefined
})

function restoreFocus(event: Event) {
  event.preventDefault()
  const target = trigger.value?.isConnected ? trigger.value : toolbar.value?.querySelector('button')
  target?.focus({ preventScroll: true })
  trigger.value = undefined
}

function fileButton(item: CuttingDispatch) {
  return h(Button, {
    variant: 'link', size: 'sm', class: 'block h-auto max-w-full truncate p-0 text-left text-inherit',
    title: item.document_no, 'data-truncate': '', 'aria-haspopup': 'dialog',
    'aria-label': `查看派发详情 ${item.document_no}`,
    onClick(event: MouseEvent) {
      trigger.value = event.currentTarget as HTMLElement
      selectedId.value = item.dispatch_id
    },
  }, () => item.document_no)
}

function formatHistoryTime(value: string | null | undefined) {
  if (!value) return '--'
  return formatTime(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`, '--', props.timezone)
}

function compactTime(value: string | null | undefined) {
  const full = formatHistoryTime(value)
  if (full === '--') return '--'
  const match = full.match(/(\d{2})月(\d{2})日\s+(\d{2}:\d{2})/)
  return match ? `${match[1]}-${match[2]} ${match[3]}` : full
}

function shipOf(item: CuttingDispatch) {
  return item.ship_no || props.projectOptions.find(project => project.project_id === item.project_id)?.ship_no || '--'
}

function segmentOf(item: CuttingDispatch) {
  return item.segment_name || '--'
}

const pageStart = computed(() => (props.historyPage - 1) * props.historyPageSize)

function targetMachine(item: CuttingDispatch) {
  return item.sent_at ? props.machineName(item.machine_ip) : '—'
}

const detailFields = computed(() => {
  const item = detail.value
  if (!item) return []
  return [
    ['船号', shipOf(item)], ['分段号', segmentOf(item)], ['文件名', item.document_no],
    ['版本', item.version ?? '未记录'], ['文件位置', item.file_location || '未记录'],
    ['目标机床', targetMachine(item)], ['派发状态', item.status_label], ['派发阶段', item.stage_label],
    ['派发时间', item.sent_at ? formatHistoryTime(item.sent_at) : '—'],
    ['加工状态', item.processing_status_label], ['加工完成时间', formatHistoryTime(item.processing_finished_at)],
    ['完成机床', item.processing_finish_by || '--'], ['时区', props.timezone],
    ['任务标识', item.task_identifier || item.dispatch_id], ['魔盒UUID', item.remote_task_id || '--'],
    ['失败原因', item.last_error || '—'],
  ]
})

const columns: ReportColumn<CuttingDispatch>[] = [
  { key: 'ship', title: '船号', min: 88, max: 88, grow: 0, render: shipOf },
  { key: 'segment', title: '分段号', min: 88, max: 88, grow: 0, render: segmentOf },
  { key: 'file', title: '文件名', min: 176, max: 312, grow: 2, render: fileButton },
  { key: 'location', title: '文件位置', min: 128, max: 232, grow: 1, render: item => item.file_location || '未记录' },
  { key: 'machine', title: '目标机床', min: 112, max: 112, grow: 0, render: targetMachine },
  { key: 'c5', title: '状态', min: 176, max: 176, grow: 0 },
  { key: 'c6', title: '派发时间', min: 136, max: 136, grow: 0 },
  { key: 'task', title: '任务标识', min: 136, max: 136, grow: 0, render: item => item.task_identifier || item.dispatch_id },
  { key: 'uuid', title: '魔盒UUID', min: 344, max: 344, grow: 0, render: item => item.remote_task_id || '--' },
  { key: 'c9', title: '失败原因', min: 176, max: 336, grow: 2 },
]
</script>

<template>
  <div class="dh-tbl-root" :aria-busy="loading">
    <AppReportTable
      aria-label="派发历史记录表"
      table-id="dispatch-history"
      :view-id="view"
      :column-visibility="visibility"
      :columns="columns"
      :items="histories"
      :row-key="item => item.dispatch_id"
      :page="historyPage"
      :page-size="historyPageSize"
      :total="historyTotal"
      :paginate="false"
      :max-height="null"
      :loading="loading"
    >
      <template #toolbar="{ resetWidths }">
        <div ref="toolbar" class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
          <ToggleGroup type="single" :model-value="view" size="sm" variant="outline" aria-label="派发历史视图"
            @update:model-value="value => { if (value === 'all' || value === 'brief') view = value }">
            <ToggleGroupItem value="all">全部列</ToggleGroupItem>
            <ToggleGroupItem value="brief">常用列</ToggleGroupItem>
          </ToggleGroup>
          <Button size="sm" variant="ghost" :disabled="loading" @click="resetWidths">恢复列宽</Button>
        </div>
        <FeedbackAlert v-if="error && histories.length" severity="error">
          <div class="flex flex-wrap items-center justify-between gap-2">
            刷新失败，仍显示上次结果。{{ error }}
            <Button variant="link" size="sm" :disabled="loading" @click="emit('retry')">重试</Button>
          </div>
        </FeedbackAlert>
      </template>
      <template #empty>
        <FeedbackAlert v-if="error" severity="error">
          <div class="flex flex-wrap items-center justify-between gap-2">
            派发记录读取失败：{{ error }}
            <Button variant="outline" size="sm" @click="emit('retry')">重试</Button>
          </div>
        </FeedbackAlert>
        <span v-else>当前条件下暂无派发记录</span>
      </template>
      <template #c5="{ row: item }">
        <span class="dh-status-group">
          <StatusBadge v-if="item.stage.endsWith('_unknown')" severity="warning">待核对</StatusBadge>
          <StatusBadge v-else :severity="item.status.endsWith('failed') ? 'error' : 'info'">{{ item.status_label }}</StatusBadge>
          <StatusBadge v-if="item.processing_status === 'completed'" severity="success"
            :title="`加工完成时间：${formatHistoryTime(item.processing_finished_at)}；完成机床：${item.processing_finish_by || '--'}`">
            已完成
          </StatusBadge>
        </span>
      </template>
      <template #c6="{ row: item }">
        <span v-if="item.sent_at" :title="formatHistoryTime(item.sent_at)">{{ compactTime(item.sent_at) }}</span>
        <span v-else>—</span>
      </template>
      <template #c9="{ row: item }">
        <span :class="item.last_error ? 'dh-err' : 'dh-muted'">{{ item.last_error || '—' }}</span>
      </template>
      <template #footer>
        <div v-if="histories.length" class="lr-pager">
          <span>第 {{ pageStart + 1 }}–{{ Math.min(pageStart + histories.length, historyTotal) }} 条，共 {{ historyTotal }} 条</span>
          <AppPagination :page="historyPage" :page-size="historyPageSize" :total="historyTotal" :disabled="loading" @page="emit('page', $event)" />
        </div>
      </template>
    </AppReportTable>
    <AppSheet :model-value="!!detail" title="派发详情" width="32rem" @close-auto-focus="restoreFocus"
      @update:model-value="open => { if (!open) selectedId = undefined }">
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-3 text-sm">
        <template v-for="[label, value] in detailFields" :key="label">
          <dt class="text-muted-foreground">{{ label }}</dt>
          <dd class="whitespace-pre-wrap select-text [overflow-wrap:anywhere]">{{ value }}</dd>
        </template>
      </dl>
      <div v-if="detail?.can_execute" class="mt-4 grid gap-2 border-t pt-4 text-sm">
        <p>原机床 {{ machineName(detail.machine_ip) }} · {{ detail.machine_ip }}</p>
        <p>材质 {{ detail.material || '—' }} · 板厚 {{ detail.thickness == null ? '—' : detail.thickness + ' mm' }} · 数量 {{ detail.quantity }}</p>
        <Button type="button" :disabled="loading" @click="emit('retryTask', detail)">
          {{ detail.remote_task_id ? '重试指派' : '按原参数继续派发' }}
        </Button>
      </div>
    </AppSheet>
  </div>
</template>

<style scoped>
.dh-tbl-root {
  --dh-fg-3: light-dark(#525866, #9ca3af);
  --dh-err-text: light-dark(#b91c1c, #fca5a5);
  font-variant-numeric: tabular-nums lining-nums;
}

.dh-tbl-root :deep([data-slot="table-container"]) { border: 0; border-radius: 0; }
.dh-tbl-root :deep(tbody td) { height: var(--report-row-height); }
.dh-err { color: var(--dh-err-text); font-weight: 500; }
.dh-muted { color: var(--dh-fg-3); }

.dh-status-group { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
</style>
