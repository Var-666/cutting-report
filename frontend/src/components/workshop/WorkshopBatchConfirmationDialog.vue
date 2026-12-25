<script setup lang="ts">
import { X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import AppDialog from '@/components/common/AppDialog.vue'
import { computed } from 'vue'
import { formatChineseDateTime as time } from '../../utils/dateDisplay'
import type { User } from '../../types/auth'
import type { WorkshopBatchConfirmation } from '../../composables/useWorkshopConfirmation'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'

const props = defineProps<{ batchConfirmation: WorkshopBatchConfirmation; user: User }>()
const batchDialogOpen = computed(() => props.batchConfirmation.visible)

const emit = defineEmits<{ close: []; submit: [] }>()

function display(value: string | null | undefined) { return value || '--' }
const batchTableColumns = [
  { key: 'c0', title: "序号", ...columnWidths.sequence, align: 'right', fixed: 'left' },
  { key: 'c1', className: 'code-column', title: "工程号", min: 112, max: 144, grow: 1, align: 'left' },
  { key: 'c2', className: 'code-column', title: "分段名", ...columnWidths.code, align: 'left' },
  { key: 'c3', className: 'code-column', title: "程序号", ...columnWidths.file, align: 'left' },
  { key: 'c4', title: "生产时间", min: 224, max: 224, grow: 0, align: 'left' }
] as const
</script>

<template>
  <AppDialog label="批量确认" :model-value="batchDialogOpen" :dismiss-outside="!batchConfirmation.saving" :dismiss-escape="!batchConfirmation.saving" @update:model-value="visible => { if (!visible) emit('close') }">
      <div class="confirmation-dialog batch-confirmation-dialog" aria-labelledby="batch-confirmation-dialog-title" tabindex="-1">
        <header><div><h2 id="batch-confirmation-dialog-title">确认以下任务由我完成</h2></div><Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="batchConfirmation.saving" @click="emit('close')"><X /></Button></header>
        <p class="batch-confirmation-intro">请核对以下 {{ batchConfirmation.tasks.length }} 项任务。确认后，任务将登记到当前工人“{{ user.display_name }}”名下。</p>
        <div class="batch-confirmation-list">
          <AppReportTable table-id="workshop-confirmation-batch" aria-label="待确认任务清单" :max-height="410" :columns="batchTableColumns" :items="batchConfirmation.tasks" :row-key="row => row.task_id" :paginate="false">
        <template #c0="{ row, index: rowIndex }">{{ rowIndex + 1 }}</template>
        <template #c1="{ row }">{{ row.project_code?.trim() || '--' }}</template>
        <template #c2="{ row }">{{ row.segment_name?.trim() || '--' }}</template>
        <template #c3="{ row }"><div :title="display(row.program_no)">{{ display(row.program_no) }}</div></template>
        <template #c4="{ row }">{{ time(row.production_time) }}</template>
      </AppReportTable>
        </div>
        <p v-if="batchConfirmation.error" class="confirmation-dialog-error" role="alert">{{ batchConfirmation.error }}</p>
        <footer><Button variant="outline" type="button" :disabled="batchConfirmation.saving" @click="emit('close')">返回检查</Button><Button type="button" :disabled="batchConfirmation.saving" @click="emit('submit')" :loading="batchConfirmation.saving">{{ batchConfirmation.saving ? '确认中…' : `确认这 ${batchConfirmation.tasks.length} 项任务` }}</Button></footer>
      </div>
    </AppDialog>
</template>
