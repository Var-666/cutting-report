<script setup lang="ts">
import { computed } from 'vue'
import type { WeldingWorkpieceRow } from '@/api/generated/types.gen'
import { weldingDisplay } from '@/utils/weldingReport'

const props = withDefaults(defineProps<{
  items: WeldingWorkpieceRow[]
  total: number
  page?: number
  pageSize?: number
}>(), { page: 1, pageSize: 10 })

const emit = defineEmits<{ page: [page: number]; open: [row: WeldingWorkpieceRow] }>()

const pageStart = computed(() => (props.page - 1) * props.pageSize)
const totalPages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
const maxLength = computed(() => Math.max(1, ...props.items.map(row => row.weld_length_m)))

const visiblePages = computed<(number | '...')[]>(() => {
  const count = totalPages.value
  const current = props.page
  if (count <= 7) return Array.from({ length: count }, (_, i) => i + 1)
  const pages: (number | '...')[] = [1]
  if (current > 3) pages.push('...')
  for (let p = Math.max(2, current - 1); p <= Math.min(count - 1, current + 1); p++) pages.push(p)
  if (current < count - 2) pages.push('...')
  pages.push(count)
  return pages
})

function barWidth(value: number) {
  return `${Math.max(4, Math.min(100, (value / maxLength.value) * 100)).toFixed(1)}%`
}

function compactEndTime(value: string) {
  if (!value) return '未记录'
  const clean = value.replace('T', ' ')
  return clean.length >= 16 ? clean.slice(0, 16) : clean
}

function handleKeydown(event: KeyboardEvent, row: WeldingWorkpieceRow) {
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  emit('open', row)
}
</script>

<template>
  <div class="wd-wp-wrap">
    <div class="wd-tbl-scroll">
      <table class="lr-dt" aria-label="焊接工件明细表">
        <colgroup>
          <col style="width: 52px;" />
          <col style="width: 100px;" />
          <col style="width: 21%;" />
          <col style="width: 176px;" />
          <col style="width: 168px;" />
          <col style="width: 152px;" />
          <col style="width: 104px;" />
          <col style="width: 72px;" />
          <col style="width: 72px;" />
        </colgroup>
        <thead>
          <tr>
            <th class="idx">序号</th>
            <th>项目号</th>
            <th>项目名称</th>
            <th>工件流水号</th>
            <th>最后作业结束</th>
            <th class="num"><i class="lr-th-dot teal" />焊接长度 (m)</th>
            <th class="num"><i class="lr-th-dot sky" />焊接时间 (h)</th>
            <th class="num">作业数</th>
            <th class="idx">详情</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(row, index) in items"
            :key="row.serial_number"
            class="welding-workpiece-row"
            tabindex="0"
            :title="`查看 ${row.serial_number} 的焊接作业`"
            @click="emit('open', row)"
            @keydown="handleKeydown($event, row)"
          >
            <td class="idx">{{ pageStart + index + 1 }}</td>
            <td>
              <span v-if="row.project_no" class="wd-code">{{ row.project_no }}</span>
              <span v-else class="wd-tag">{{ row.project_status === 'ambiguous' ? '归属待核实' : '未归属' }}</span>
            </td>
            <td :class="row.project_name ? 'primary' : 'wd-muted'" :title="row.project_name || undefined">
              {{ row.project_name ?? '—' }}
            </td>
            <td class="code" :title="row.serial_number">{{ row.serial_number }}</td>
            <td class="wd-muted" :title="weldingDisplay(row.end_time, 'end_time')">{{ compactEndTime(row.end_time) }}</td>
            <td class="num">
              <span class="lr-bar-cell">
                <span class="lr-mini-bar teal"><i :style="{ width: barWidth(row.weld_length_m) }" /></span>
                <span>{{ weldingDisplay(row.weld_length_m, 'weld_length_m', 1) }}</span>
              </span>
            </td>
            <td class="num">{{ weldingDisplay(row.working_hours, 'working_hours', 2) }}</td>
            <td class="num">{{ weldingDisplay(row.job_count, 'job_count') }}</td>
            <td class="idx">
              <button type="button" class="wd-row-btn" @click.stop="emit('open', row)">查看</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="total > 0" class="lr-pager">
      <div class="lr-pg-left">
        <span>第 {{ pageStart + 1 }}–{{ Math.min(pageStart + items.length, total) }} 条，共 {{ total }} 条</span>
      </div>
      <div class="lr-pg-nav">
        <button
          type="button"
          data-slot="lr-page"
          class="lr-pg-btn"
          :disabled="page <= 1"
          aria-label="上一页"
          @click="emit('page', page - 1)"
        >
          ‹
        </button>
        <template v-for="(item, i) in visiblePages" :key="`${item}-${i}`">
          <span v-if="item === '...'" class="wd-pg-ellipsis">…</span>
          <button
            v-else
            type="button"
            data-slot="lr-page"
            class="lr-pg-btn"
            :class="{ active: item === page }"
            @click="emit('page', item)"
          >
            {{ item }}
          </button>
        </template>
        <button
          type="button"
          data-slot="lr-page"
          class="lr-pg-btn"
          :disabled="page >= totalPages"
          aria-label="下一页"
          @click="emit('page', page + 1)"
        >
          ›
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.wd-wp-wrap {
  --wt-card: light-dark(#ffffff, #1c1c1f);
  --wt-tfoot: light-dark(#f9fafb, #222226);
  --wt-slot: light-dark(#f3f4f6, rgb(255 255 255 / .065));
  --wt-hover: light-dark(rgb(15 23 42 / .028), rgb(255 255 255 / .035));
  --wt-border: light-dark(rgb(15 23 42 / .08), rgb(255 255 255 / .08));
  --wt-border-strong: light-dark(rgb(15 23 42 / .14), rgb(255 255 255 / .15));
  --wt-fg: light-dark(#111827, #f3f3f5);
  --wt-fg-2: light-dark(#374151, #d4d4d8);
  --wt-fg-3: light-dark(#64748b, #9ca3af);
  --wt-teal: light-dark(#0d9488, #2dd4bf);
  --wt-sky: light-dark(#0284c7, #38bdf8);
  --wt-scroll: light-dark(rgb(17 24 39 / .16), rgb(255 255 255 / .18));
  font-variant-numeric: tabular-nums lining-nums;
}

.wd-tbl-scroll { overflow-x: auto; scrollbar-width: thin; scrollbar-color: transparent transparent; }
.wd-wp-wrap:hover .wd-tbl-scroll { scrollbar-color: var(--wt-scroll) transparent; }
.wd-tbl-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.wd-tbl-scroll::-webkit-scrollbar-thumb { background: transparent; border-radius: 99px; }
.wd-wp-wrap:hover .wd-tbl-scroll::-webkit-scrollbar-thumb { background: var(--wt-scroll); }

.lr-dt { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; font-size: 13px; }
.lr-dt thead th {
  padding: 10px 14px;
  border-bottom: 1px solid var(--wt-border);
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--wt-fg-2);
  white-space: nowrap;
  background: var(--wt-tfoot);
}
.lr-dt th.num, .lr-dt td.num { text-align: right; }
.lr-dt th.idx, .lr-dt td.idx { text-align: center; padding-left: 10px; padding-right: 10px; color: var(--wt-fg-3); }
.lr-dt tbody td {
  height: 44px;
  padding: 0 14px;
  border-bottom: 1px solid var(--wt-border);
  color: var(--wt-fg-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lr-dt tbody tr:last-child td { border-bottom: 0; }
.welding-workpiece-row { cursor: pointer; }
.welding-workpiece-row:hover td { background: var(--wt-hover); }
.welding-workpiece-row:focus-visible { outline: 2px solid var(--wt-teal); outline-offset: -2px; }
.lr-dt td.primary { color: var(--wt-fg); font-weight: 600; }
.lr-dt td.code, .wd-code { font-family: ui-monospace, 'SF Mono', Menlo, monospace; font-size: 12.5px; color: var(--wt-fg); }
.wd-muted { color: var(--wt-fg-3); }
.wd-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 550;
  background: var(--wt-tfoot);
  border: 1px solid var(--wt-border);
  color: var(--wt-fg-3);
}
.lr-th-dot { display: inline-block; width: 6px; height: 6px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
.lr-th-dot.teal { background: var(--wt-teal); }
.lr-th-dot.sky { background: var(--wt-sky); }
.lr-bar-cell { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; }
.lr-bar-cell > span:last-child { min-width: 52px; text-align: right; color: var(--wt-fg); font-weight: 600; }
.lr-mini-bar { width: 42px; height: 4.5px; border-radius: 99px; background: var(--wt-slot); overflow: hidden; flex-shrink: 0; }
.lr-mini-bar i { display: block; height: 100%; border-radius: 99px; }
.lr-mini-bar.teal i { background: var(--wt-teal); }
.wd-row-btn {
  appearance: none;
  border: 1px solid var(--wt-border-strong);
  background: var(--wt-card);
  color: var(--wt-fg-2);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  height: 26px;
  padding: 0 10px;
  border-radius: 6px;
  cursor: pointer;
}
.wd-row-btn:hover { background: var(--wt-hover); color: var(--wt-fg); }

.lr-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 18px;
  border-top: 1px solid var(--wt-border);
  font-size: 12px;
  color: var(--wt-fg-3);
}
.lr-pg-left { display: flex; align-items: center; gap: 8px; white-space: nowrap; }
.lr-pg-nav { display: flex; align-items: center; gap: 3px; }
.lr-pg-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--wt-fg-2);
  font: inherit;
  font-size: 12px;
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
}
.lr-pg-btn:hover:not(:disabled) { background: var(--wt-hover); color: var(--wt-fg); }
.lr-pg-btn.active { background: var(--wt-slot); border-color: var(--wt-border); color: var(--wt-fg); font-weight: 600; }
.lr-pg-btn:disabled { opacity: .35; cursor: not-allowed; }
.wd-pg-ellipsis { padding: 0 4px; color: var(--wt-fg-3); }
</style>
