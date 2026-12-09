<script setup lang="ts">
import { NButton } from 'naive-ui'
import { RouterLink } from 'vue-router'
import type { WeldingWorkpiecesReport } from '../api/generated/types.gen'
import AppIcon from './AppIcon.vue'
import ReportTrendPanel from './ReportTrendPanel.vue'
import WeldingWorkpieceTable from './WeldingWorkpieceTable.vue'

defineProps<{
  report: WeldingWorkpiecesReport
  appliedLabel: string
  updating: boolean
  preparing: boolean
}>()
const emit = defineEmits<{ page: [page: number]; open: [serial: string] }>()
</script>

<template>
  <ReportTrendPanel
    class="welding-results"
    title="焊接工件明细"
    :show-chart="false"
    :height="report.items.length ? undefined : 128"
    :loading="report.items.length > 0 && updating"
    :has-data="report.items.length > 0"
    :empty="report.items.length === 0"
    empty-title="当前条件下暂无焊接工件"
    empty-message="可在上方调整日期、设备或项目。"
    retry-label=""
    fit-table-content
  >
    <template #actions>
      <span v-if="preparing" role="status">后台正在准备焊接报表</span>
      <div class="welding-history-actions">
        <RouterLink v-slot="{ href, navigate }" :to="{ name: 'welding-report-history' }" custom>
          <NButton tag="a" :href="href" type="primary" secondary size="tiny" class="welding-history-link" @click="navigate">
            <template #icon><AppIcon name="clock" :size="14" tone="current" /></template>
            生成与历史
          </NButton>
        </RouterLink>
      </div>
    </template>
    <template #summary>
      <div class="welding-results-summary">
        <span>{{ appliedLabel }}</span>
        <span>{{ report.total }} 件工件 · {{ report.summary.job_count }} 条作业</span>
        <span v-if="report.workpiece_jobs_limited">部分工件的作业未纳入明细快照，可缩小查询范围后查看</span>
      </div>
    </template>
    <template #table>
      <WeldingWorkpieceTable :items="report.items" :total="report.total" :page="report.query.page" :page-size="report.query.page_size"
        @page="emit('page', $event)" @open="emit('open', $event.serial_number)" />
    </template>
  </ReportTrendPanel>
</template>

<style scoped>
.welding-history-actions { margin-inline-start:auto; justify-content:flex-end; }
.welding-history-link :deep(.n-button__content) { color:inherit; font:inherit; }
.welding-results :deep(.report-trend-panel__content.is-obscured) { display:none; }
.welding-results :deep(.report-panel-state--empty) { margin:0; border:0; text-align:center; }
.welding-results :deep(.report-panel-state--empty .n-empty__description) { color:var(--text-color-2); font-weight:600; }
.welding-results :deep(.report-panel-state--empty .n-empty__extra) { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.welding-results-summary { display:flex; flex-wrap:wrap; justify-content:space-between; gap:var(--space-2) var(--space-4); }
.welding-results-summary { margin:0; padding:var(--space-3) var(--space-4) 0; color:var(--text-color-2); font-size:var(--font-auxiliary); }
</style>
