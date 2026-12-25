<script setup lang="ts">
import { Popover, PopoverTrigger, PopoverContent } from '@/components/ui/popover'
import { Button } from '@/components/ui/button'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { computed } from 'vue'
import type { EmailDelivery } from '../../types/automation'

const props = defineProps<{ delivery: Pick<EmailDelivery, 'recipients' | 'recipient_results'>; compact?: boolean }>()
const labels: Record<string, string> = { unknown: '结果待核对', not_accepted: '服务器未接收（人工核对）', refused: '服务器拒收' }
const tones: Record<string, 'success' | 'warning' | 'error' | undefined> = { accepted: 'success', unknown: 'warning', not_accepted: 'error', refused: 'error' }
const recipients = computed(() => [...new Set([...props.delivery.recipients, ...Object.keys(props.delivery.recipient_results)])].map(address => {
  const result = props.delivery.recipient_results[address]
  const status = result?.status
  const detail = result && result.status !== 'accepted' ? `${labels[result.status] || result.status}${result.code ? ` ${result.code}` : ''}` : ''
  const type: 'success' | 'warning' | 'error' | 'default' = tones[status || ''] ?? 'default'
  const title = detail ? `${address} · ${detail}` : address
  return { address, detail, title, type, accessibleLabel: status === 'accepted' ? `${address} · 已接收` : title }
}))
</script>

<template>
  <div class="recipient-list" :class="{ 'recipient-list--compact': compact }" aria-label="收件人">
    <StatusBadge v-for="item in (compact ? recipients.slice(0, 1) : recipients)" :key="item.address" :severity="item.type"
      :title="item.title" :aria-label="item.accessibleLabel">
      <span class="recipient-address">{{ item.address }}</span><span v-if="!compact && item.detail" class="recipient-result">{{ item.detail }}</span>
    </StatusBadge>
    <Popover v-if="compact && recipients.length > 1">
      <PopoverTrigger as-child><Button size="xs" variant="ghost" :aria-label="`查看全部 ${recipients.length} 位收件人`">+{{ recipients.length - 1 }}</Button></PopoverTrigger>
      <PopoverContent align="start" class="max-h-[50vh] w-[min(520px,95vw)] overflow-auto">
      <AutomationRecipientTags :delivery="delivery" />
    </PopoverContent></Popover>
    <span v-if="!recipients.length">—</span>
  </div>
</template>

<style scoped>
.recipient-list { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-1); min-width:0; }
.recipient-list--compact { flex-wrap:nowrap; white-space:nowrap; }
.recipient-list--compact :deep([data-slot="badge"]) { flex-shrink:1; }
.recipient-list :deep([data-slot="badge"]) { min-width:0; max-width:100%; }
.recipient-address { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.recipient-result { flex:none; font-size:var(--font-auxiliary); }
.recipient-list > button { flex:none; }
</style>
