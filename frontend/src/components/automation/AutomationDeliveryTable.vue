<script setup lang="ts">
import AppReportTable from '@/components/common/AppReportTable.vue'
import AutomationRecipientTags from './AutomationRecipientTags.vue'
import { formatChineseDate, formatChineseDateTime } from '../../utils/dateDisplay'
import type { EmailDelivery } from '../../types/automation'

defineProps<{
  deliveries: EmailDelivery[]
  deliveryTotal: number
  deliveryPage: number
  deliveryLoading: boolean
  retryBlocked?: boolean
  paginate: boolean
  searching?: boolean
  deliveryLabels: Record<string, string>
}>()

const emit = defineEmits<{
  page: [page: number]
  retry: [item: EmailDelivery]
  open: [item: EmailDelivery]
}>()

// No trailing "操作" column: actions live in the top-right triage card,
// and failed/unknown status labels stay clickable for historical pages.
const deliveryTableColumns = [
  { key: 'c0', title: '创建时间', width: 176, align: 'left' },
  { key: 'c1', title: '任务', minWidth: 220, align: 'left' },
  { key: 'c2', title: '报表期间', width: 152, align: 'left' },
  { key: 'c3', title: '收件人', minWidth: 240, align: 'left' },
  { key: 'c4', title: '状态', width: 120, align: 'left' },
  { key: 'c5', title: '尝试', width: 88, align: 'right' },
  { key: 'c6', title: '回执 / 原因', minWidth: 220, align: 'left' },
] as const

function statusTone(status: string) {
  if (status === 'sent') return { dot: 'var(--home-ok)', text: 'var(--home-ok-text)', cls: 'is-sent' }
  if (status === 'failed') return { dot: 'var(--home-err)', text: 'var(--home-err-text)', cls: 'is-failed' }
  if (status === 'unknown' || status === 'retry_wait') return { dot: 'var(--home-weld)', text: 'var(--home-weld-text)', cls: 'is-unknown' }
  return { dot: 'var(--home-prof)', text: 'var(--home-prof-text)', cls: 'is-neutral' }
}
</script>

<template>
  <div class="delivery-table-root">
    <AppReportTable
      :columns="deliveryTableColumns"
      :items="deliveries"
      :row-key="item => item.delivery_id"
      :paginate="paginate"
      :total="deliveryTotal"
      :page="deliveryPage"
      :page-size="10"
      :max-height="null"
      :loading="deliveryLoading"
      aria-label="邮件发送记录"
      @page="emit('page', $event)"
    >
      <template #c0="{ row: item }">
        <span class="font-mono text-xs text-muted-foreground tabular-nums">{{ formatChineseDateTime(item.created_at) }}</span>
      </template>
      <template #c1="{ row: item }">
        <strong class="font-medium text-foreground" :title="item.subject">{{ item.schedule_name }}</strong>
      </template>
      <template #c2="{ row: item }">
        <span class="text-xs text-muted-foreground">
          {{ item.query_start && item.query_end ? `${formatChineseDateTime(item.query_start)} ～ ${formatChineseDateTime(item.query_end)}` : formatChineseDate(item.report_date) }}
        </span>
      </template>
      <template #c3="{ row: item }">
        <AutomationRecipientTags :delivery="item" compact />
      </template>
      <template #c4="{ row: item }">
        <button
          v-if="item.status === 'unknown'"
          type="button"
          data-slot="status-action"
          class="inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-xs font-medium underline-offset-4 hover:underline"
          :class="statusTone(item.status).cls"
          :style="{ color: statusTone(item.status).text }"
          :aria-label="`核对结果：${item.schedule_name}`"
          :title="`点击核对「${item.schedule_name}」的送达结果`"
          @click="emit('open', item)"
        >
          <i class="size-1.5 shrink-0 rounded-full" :style="{ background: statusTone(item.status).dot }" aria-hidden="true" />
          {{ deliveryLabels[item.status] || item.status }}
        </button>
        <button
          v-else-if="item.status === 'failed'"
          type="button"
          data-slot="status-action"
          class="inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-xs font-medium underline-offset-4 hover:underline"
          :class="statusTone(item.status).cls"
          :style="{ color: statusTone(item.status).text }"
          :aria-label="`重新发送：${item.schedule_name}`"
          :title="`点击重新发送「${item.schedule_name}」`"
          :disabled="retryBlocked"
          @click="emit('retry', item)"
        >
          <i class="size-1.5 shrink-0 rounded-full" :style="{ background: statusTone(item.status).dot }" aria-hidden="true" />
          {{ deliveryLabels[item.status] || item.status }}
        </button>
        <span
          v-else
          class="inline-flex items-center gap-1.5 text-xs font-medium"
          :class="statusTone(item.status).cls"
          :style="{ color: statusTone(item.status).text }"
        >
          <i class="size-1.5 shrink-0 rounded-full" :style="{ background: statusTone(item.status).dot }" aria-hidden="true" />
          {{ deliveryLabels[item.status] || item.status }}
        </span>
      </template>
      <template #c5="{ row: item }">
        <span class="font-mono text-xs text-muted-foreground tabular-nums">{{ item.attempt_count }} / {{ item.max_attempts }}</span>
      </template>
      <template #c6="{ row: item }">
        <span
          class="error-cell text-xs"
          :style="item.status === 'failed' || item.status === 'unknown' ? { color: statusTone(item.status).text } : undefined"
          :title="item.last_error || ''"
        >
          {{ item.sent_at ? formatChineseDateTime(item.sent_at) : item.last_error || '—' }}
        </span>
      </template>
      <template #empty>{{ searching ? '未找到匹配的邮件发送记录。' : '尚无邮件发送记录，任务执行后会显示在这里。' }}</template>
    </AppReportTable>
  </div>
</template>

<style scoped src="./tableCells.css"></style>
<style scoped>
.delivery-table-root :deep(tr:has(.is-failed) > td:first-child) {
  box-shadow: inset 2.5px 0 0 var(--home-err);
}
.delivery-table-root :deep(tr:has(.is-unknown) > td:first-child) {
  box-shadow: inset 2.5px 0 0 var(--home-weld);
}
.delivery-table-root :deep([data-slot="table-container"]) {
  border: 0;
  border-radius: 0;
}
</style>
