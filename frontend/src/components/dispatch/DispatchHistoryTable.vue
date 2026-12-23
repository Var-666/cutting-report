<script setup lang="ts">
import { computed } from 'vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { ReportColumn } from '@/types/reportTable'
import type { CuttingDispatch, CuttingProject } from '../../types/cutting'
import { parseCuttingInstructionFilename } from '../../utils/cuttingInstructionName'
import { formatChineseDateTime as formatTime } from '../../utils/dateDisplay'

const props = withDefaults(defineProps<{
  histories: CuttingDispatch[]
  historyTotal: number
  historyPage: number
  historyPageSize: number
  loading: boolean
  projectOptions: CuttingProject[]
  machineName: (ip: string) => string
  timezone?: string
}>(), { timezone: 'Asia/Shanghai' })
const emit = defineEmits<{ page: [page: number] }>()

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
  return item.segment_name || parseCuttingInstructionFilename(item.document_no)?.intermediateProduct || '--'
}

const totalPages = computed(() => Math.max(1, Math.ceil(props.historyTotal / props.historyPageSize)))
const pageStart = computed(() => (props.historyPage - 1) * props.historyPageSize)

const visiblePages = computed(() => {
  const total = totalPages.value
  const current = props.historyPage
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const items: (number | '...')[] = [1]
  if (current > 3) items.push('...')
  for (let p = Math.max(2, current - 1); p <= Math.min(total - 1, current + 1); p++) items.push(p)
  if (current < total - 2) items.push('...')
  items.push(total)
  return items
})

const columns: ReportColumn<CuttingDispatch>[] = [
  { key: 'ship', title: '船号', render: shipOf },
  { key: 'segment', title: '分段号', render: segmentOf },
  { key: 'file', title: '文件名', render: item => item.document_no },
  { key: 'location', title: '文件位置', render: item => item.file_location || '未记录' },
  { key: 'machine', title: '目标机床', render: item => item.sent_at ? props.machineName(item.machine_ip) : '—' },
  { key: 'c5', title: '状态' },
  { key: 'c6', title: '派发时间' },
  { key: 'task', title: '任务标识', render: item => item.task_identifier || item.dispatch_id },
  { key: 'uuid', title: '魔盒UUID', render: item => item.remote_task_id || '--' },
  { key: 'c9', title: '失败原因' },
]
</script>

<template>
  <div class="dh-tbl-root" :aria-busy="loading">
    <AppReportTable
      aria-label="派发历史记录表"
      :columns="columns"
      :items="histories"
      :row-key="item => item.dispatch_id"
      :page="historyPage"
      :paginate="false"
      :max-height="null"
      :loading="loading"
    >
      <template #c5="{ row: item }">
        <span class="dh-status-group">
          <span class="dh-pill" :class="item.status === 'failed' ? 'err' : 'sky'"><i />{{ item.status_label }}</span>
          <span
            v-if="item.processing_status === 'completed'"
            class="dh-pill ok"
            :title="`加工完成时间：${formatHistoryTime(item.processing_finished_at)}；完成机床：${item.processing_finish_by || '--'}`"
          >
            <i />已完成
          </span>
        </span>
      </template>
      <template #c6="{ row: item }">
        <span v-if="item.sent_at" :title="formatHistoryTime(item.sent_at)">{{ compactTime(item.sent_at) }}</span>
        <span v-else>—</span>
      </template>
      <template #c9="{ row: item }">
        <span :class="item.last_error ? 'dh-err' : 'dh-muted'">{{ item.last_error || '—' }}</span>
      </template>
    </AppReportTable>

    <div class="lr-pager">
      <div class="lr-pg-left">
        <span>第 {{ historyTotal ? pageStart + 1 : 0 }}–{{ Math.min(pageStart + histories.length, historyTotal) }} 条，共 {{ historyTotal }} 条</span>
      </div>
      <div class="lr-pg-nav">
        <button type="button" data-slot="dh-page" class="lr-pg-btn" :disabled="historyPage <= 1 || loading" aria-label="上一页" @click="emit('page', historyPage - 1)">‹</button>
        <template v-for="(item, i) in visiblePages" :key="`${item}-${i}`">
          <span v-if="item === '...'" class="lr-pg-ellipsis">…</span>
          <button
            v-else
            type="button"
            data-slot="dh-page"
            class="lr-pg-btn"
            :class="{ active: item === historyPage }"
            :disabled="loading"
            @click="emit('page', item)"
          >
            {{ item }}
          </button>
        </template>
        <button type="button" data-slot="dh-page" class="lr-pg-btn" :disabled="historyPage >= totalPages || loading" aria-label="下一页" @click="emit('page', historyPage + 1)">›</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dh-tbl-root {
  --dh-fg-3: light-dark(#525866, #9ca3af);
  --dh-teal-text: light-dark(#0f766e, #5eead4);
  --dh-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --dh-sky-text: light-dark(#0369a1, #7dd3fc);
  --dh-sky-soft: light-dark(rgb(2 132 199 / .10), rgb(56 189 248 / .14));
  --dh-err-text: light-dark(#b91c1c, #fca5a5);
  --dh-err-soft: light-dark(rgb(220 38 38 / .09), rgb(248 113 113 / .15));
  font-variant-numeric: tabular-nums lining-nums;
}

.dh-tbl-root :deep([data-slot="table-container"]) { border: 0; border-radius: 0; }
.dh-tbl-root :deep(tbody td) { height: var(--report-row-height); }
.dh-err { color: var(--dh-err-text); font-weight: 500; }
.dh-muted { color: var(--dh-fg-3); }

.dh-status-group { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.dh-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border-radius: 99px;
  font-size: 12px;
  font-weight: 550;
  white-space: nowrap;
}
.dh-pill i { width: 5.5px; height: 5.5px; border-radius: 99px; background: currentColor; }
.dh-pill.ok { background: var(--dh-teal-soft); color: var(--dh-teal-text); }
.dh-pill.sky { background: var(--dh-sky-soft); color: var(--dh-sky-text); }
.dh-pill.err { background: var(--dh-err-soft); color: var(--dh-err-text); font-weight: 600; }
</style>
