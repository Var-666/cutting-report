<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button } from '@/components/ui/button'
import AppSheet from '@/components/common/AppSheet.vue'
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

const detailItem = ref<CuttingDispatch | null>(null)
const detailOpen = computed({
  get: () => detailItem.value !== null,
  set: value => { if (!value) detailItem.value = null },
})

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

const detailRows = computed(() => {
  const item = detailItem.value
  if (!item) return []
  return [
    { label: '船号', value: shipOf(item), mono: true },
    { label: '分段号', value: segmentOf(item), mono: true },
    { label: '数量', value: `${item.quantity} 件`, mono: false },
    { label: '目标机床', value: props.machineName(item.machine_ip), mono: false },
    { label: '状态', value: `${item.status_label}${item.processing_status === 'completed' ? ' · 已完成' : ''}`, mono: false },
    { label: '完成机床', value: item.processing_finish_by || '--', mono: true },
    { label: '任务标识', value: item.task_identifier || item.dispatch_id, mono: true },
    { label: '魔盒UUID', value: item.remote_task_id || '--', mono: true },
    { label: '文件位置', value: item.file_location || '未记录', mono: true },
    { label: '失败原因', value: item.last_error || '--', mono: false, isError: Boolean(item.last_error) },
    { label: '创建时间', value: formatTime(item.created_at), mono: false },
    { label: '成功派发时间', value: formatHistoryTime(item.sent_at), mono: false },
    { label: '加工完成时间', value: formatHistoryTime(item.processing_finished_at), mono: false },
  ]
})
</script>

<template>
  <div class="dh-tbl-root" :aria-busy="loading">
    <div class="dh-tbl-wrap">
      <table class="dh-dt" aria-label="派发历史记录表">
        <colgroup>
          <col style="width: 10%" />
          <col style="width: 8%" />
          <col style="width: 21%" />
          <col style="width: 6%" />
          <col style="width: 11%" />
          <col style="width: 15%" />
          <col style="width: 11%" />
          <col style="width: 11%" />
          <col style="width: 7%" />
        </colgroup>
        <thead>
          <tr>
            <th>船号</th>
            <th>分段号</th>
            <th>文件名</th>
            <th class="num">数量</th>
            <th>目标机床</th>
            <th>状态</th>
            <th>派发时间</th>
            <th>失败原因</th>
            <th class="center">详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in histories" :key="item.dispatch_id">
            <td class="mono" :title="shipOf(item)">{{ shipOf(item) }}</td>
            <td class="mono" :title="segmentOf(item)">{{ segmentOf(item) }}</td>
            <td class="primary" :title="item.document_no">{{ item.document_no }}</td>
            <td class="num">{{ item.quantity }}</td>
            <td :title="machineName(item.machine_ip)">{{ machineName(item.machine_ip) }}</td>
            <td>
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
            </td>
            <td :title="formatHistoryTime(item.sent_at || item.created_at)">{{ compactTime(item.sent_at || item.created_at) }}</td>
            <td :class="item.last_error ? 'dh-err' : 'dh-muted'" :title="item.last_error || undefined">{{ item.last_error || '—' }}</td>
            <td class="center">
              <Button variant="outline" size="xs" class="dh-view-btn" @click="detailItem = item">查看</Button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="dh-pager">
      <div class="dh-pg-left">
        <span>第 {{ historyTotal ? pageStart + 1 : 0 }}–{{ Math.min(pageStart + histories.length, historyTotal) }} 条，共 {{ historyTotal }} 条</span>
      </div>
      <div class="dh-pg-nav">
        <button type="button" data-slot="dh-page" class="dh-pg-btn" :disabled="historyPage <= 1 || loading" aria-label="上一页" @click="emit('page', historyPage - 1)">‹</button>
        <template v-for="(item, i) in visiblePages" :key="`${item}-${i}`">
          <span v-if="item === '...'" class="dh-pg-ellipsis">…</span>
          <button
            v-else
            type="button"
            data-slot="dh-page"
            class="dh-pg-btn"
            :class="{ active: item === historyPage }"
            :disabled="loading"
            @click="emit('page', item)"
          >
            {{ item }}
          </button>
        </template>
        <button type="button" data-slot="dh-page" class="dh-pg-btn" :disabled="historyPage >= totalPages || loading" aria-label="下一页" @click="emit('page', historyPage + 1)">›</button>
      </div>
    </div>

    <!-- 完整字段详情抽屉（包含文件位置、任务标识、魔盒UUID 与全部时间戳） -->
    <AppSheet v-model="detailOpen" width="460px" :title="detailItem?.document_no || '派发详情'">
      <dl class="dh-kv-list">
        <div v-for="row in detailRows" :key="row.label" class="dh-kv">
          <dt>{{ row.label }}</dt>
          <dd :class="{ mono: row.mono, 'is-err': row.isError }">{{ row.value }}</dd>
        </div>
      </dl>
    </AppSheet>
  </div>
</template>

<style scoped>
.dh-tbl-root {
  --dh-tfoot: light-dark(#f9fafb, #222226);
  --dh-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --dh-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --dh-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --dh-fg: light-dark(#111827, #f3f3f5);
  --dh-fg-2: light-dark(#374151, #d4d4d8);
  --dh-fg-3: light-dark(#525866, #9ca3af);
  --dh-teal-text: light-dark(#0f766e, #5eead4);
  --dh-teal-soft: light-dark(rgb(13 148 136 / .10), rgb(45 212 191 / .14));
  --dh-sky-text: light-dark(#0369a1, #7dd3fc);
  --dh-sky-soft: light-dark(rgb(2 132 199 / .10), rgb(56 189 248 / .14));
  --dh-err-text: light-dark(#b91c1c, #fca5a5);
  --dh-err-soft: light-dark(rgb(220 38 38 / .09), rgb(248 113 113 / .15));
  --dh-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  --dh-scroll-hover: light-dark(rgb(17 24 39 / .30), rgb(255 255 255 / .32));
  font-variant-numeric: tabular-nums lining-nums;
}

.dh-tbl-wrap {
  overflow-x: auto;
  scrollbar-width: thin;
  scrollbar-color: transparent transparent;
}
.dh-tbl-root:hover .dh-tbl-wrap { scrollbar-color: var(--dh-scroll) transparent; }
.dh-tbl-wrap::-webkit-scrollbar { width: 6px; height: 6px; }
.dh-tbl-wrap::-webkit-scrollbar-track, .dh-tbl-wrap::-webkit-scrollbar-corner { background: transparent; }
.dh-tbl-wrap::-webkit-scrollbar-button { display: none; width: 0; height: 0; }
.dh-tbl-wrap::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.dh-tbl-root:hover .dh-tbl-wrap::-webkit-scrollbar-thumb { background: var(--dh-scroll); }
.dh-tbl-wrap::-webkit-scrollbar-thumb:hover { background: var(--dh-scroll-hover); }

.dh-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.dh-dt thead th {
  padding: 10px 12px;
  border-bottom: 1px solid var(--dh-border);
  background: var(--dh-tfoot);
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--dh-fg-2);
  white-space: nowrap;
}
.dh-dt th:first-child, .dh-dt td:first-child { padding-left: 18px; }
.dh-dt th:last-child, .dh-dt td:last-child { padding-right: 18px; }
.dh-dt th.num, .dh-dt td.num { text-align: right; }
.dh-dt th.center, .dh-dt td.center { text-align: center; }
.dh-dt tbody td {
  height: 44px;
  padding: 0 12px;
  border-bottom: 1px solid var(--dh-border);
  color: var(--dh-fg-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dh-dt tbody tr:last-child td { border-bottom: 0; }
.dh-dt tbody tr:hover td { background: var(--dh-hover); }
.dh-dt td.primary { color: var(--dh-fg); font-weight: 600; }
.dh-dt td.mono { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12.5px; color: var(--dh-fg-2); }
.dh-err { color: var(--dh-err-text) !important; font-weight: 500; }
.dh-muted { color: var(--dh-fg-3) !important; }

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
.dh-view-btn { height: 26px; padding-inline: 10px; font-size: 12px; }

.dh-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 18px;
  border-top: 1px solid var(--dh-border);
  font-size: 12px;
  color: var(--dh-fg-3);
}
.dh-pg-left { white-space: nowrap; }
.dh-pg-nav { display: flex; align-items: center; gap: 3px; }
.dh-pg-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--dh-fg-2);
  font: inherit;
  font-size: 12px;
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
}
.dh-pg-btn:hover:not(:disabled) { background: var(--dh-hover); color: var(--dh-fg); }
.dh-pg-btn.active { background: var(--dh-slot); border-color: var(--dh-border); color: var(--dh-fg); font-weight: 600; }
.dh-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.dh-pg-ellipsis { padding: 0 4px; color: var(--dh-fg-3); }

.dh-kv-list { margin: 0; display: flex; flex-direction: column; gap: 12px; }
.dh-kv { display: flex; flex-direction: column; gap: 3px; padding-bottom: 10px; border-bottom: 1px solid var(--dh-border); }
.dh-kv:last-child { border-bottom: 0; padding-bottom: 0; }
.dh-kv dt { font-size: 12px; color: var(--dh-fg-3); }
.dh-kv dd { margin: 0; font-size: 13px; color: var(--dh-fg); word-break: break-all; }
.dh-kv dd.mono { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12.5px; }
.dh-kv dd.is-err { color: var(--dh-err-text); font-weight: 500; }
</style>
