<script setup lang="ts">
import { Button } from '@/components/ui/button'
import StatusBadge from '@/components/common/StatusBadge.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import AutomationRecipientTags from './AutomationRecipientTags.vue'
import { formatChineseDateTime as formatDateTime } from '../../utils/dateDisplay'
import type { EmailDelivery } from '../../types/automation'
import { formatChineseDate } from '../../utils/dateDisplay'

defineProps<{ deliveries: EmailDelivery[]; deliveryTotal: number; deliveryPage: number; deliveryLoading: boolean; paginate: boolean; searching?: boolean; deliveryLabels: Record<string,string> }>()
const emit = defineEmits<{ page: [page: number]; retry: [item: EmailDelivery]; open: [item: EmailDelivery] }>()

const deliveryTableColumns = [
  { key: 'c0', title: '创建时间', width: 184, align: 'left' },
  { key: 'c1', title: '任务', minWidth: 240, align: 'left' },
  { key: 'c2', title: '报表期间', width: 152, align: 'left' },
  { key: 'c3', title: '收件人', minWidth: 260, align: 'left' },
  { key: 'c4', title: '状态', width: 112, align: 'center' },
  { key: 'c5', title: '尝试', width: 96, align: 'right' },
  { key: 'c6', title: '结果', minWidth: 240, align: 'left' },
  { key: 'c7', title: '操作', width: 112, align: 'center', fixed: 'right' },
] as const
</script>

<template>
  <AppReportTable :columns="deliveryTableColumns" :items="deliveries" :row-key="item => item.delivery_id" :paginate="paginate" :total="deliveryTotal" :page="deliveryPage" :page-size="10" :max-height="null" :loading="deliveryLoading" aria-label="邮件发送记录" @page="emit('page', $event)">
          <template #c0="{ row: item }">{{ formatDateTime(item.created_at) }}</template>
          <template #c1="{ row: item }"><strong :title="item.subject">{{ item.schedule_name }}</strong></template>
          <template #c2="{ row: item }">
            {{ item.query_start && item.query_end ? `${formatDateTime(item.query_start)} ～ ${formatDateTime(item.query_end)}` : formatChineseDate(item.report_date) }}
          </template>
          <template #c3="{ row: item }"><AutomationRecipientTags :delivery="item" compact /></template>
          <template #c4="{ row: item }"><StatusBadge class="delivery-status" :class="item.status" :severity="item.status === 'sent' ? 'success' : item.status === 'failed' ? 'error' : item.status === 'unknown' ? 'warning' : 'info'">{{ deliveryLabels[item.status] || item.status }}</StatusBadge></template>
          <template #c5="{ row: item }">{{ item.attempt_count }} / {{ item.max_attempts }}</template>
          <template #c6="{ row: item }"><span class="error-cell" :title="item.last_error || ''">{{ item.sent_at ? formatDateTime(item.sent_at) : item.last_error || '—' }}</span></template>
          <template #c7="{ row: item }"><div class="delivery-actions"><Button variant="outline" v-if="item.status === 'failed'" type="button" @click="emit('retry', item)">重新发送</Button><Button variant="outline" v-else-if="item.status === 'unknown'" type="button" @click="emit('open', item)">核对结果</Button><span v-else>—</span></div></template>
          <template #empty>{{ searching ? '未找到匹配的邮件发送记录。' : '尚无邮件发送记录，任务执行后会显示在这里。' }}</template>
        </AppReportTable>
</template>

<style scoped src="./tableCells.css"></style>
