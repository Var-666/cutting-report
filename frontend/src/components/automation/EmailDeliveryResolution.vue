<script setup lang="ts">
import { Field, FieldError, FieldLabel, FieldLegend, FieldSet } from '@/components/ui/field'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Item, ItemContent, ItemDescription, ItemTitle } from '@/components/ui/item'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import type { PropType } from 'vue'
import type { EmailDelivery, RecipientOutcome } from '@/types/automation'

import { toError } from '@/utils/errors'

import { computed, onActivated, onDeactivated, onUnmounted, reactive, ref, watch } from 'vue'
import { listEmailDeliveryResolutions, resolveEmailDelivery } from '@/api/automation.ts'
import { formatChineseDateTime } from '@/utils/dateDisplay.ts'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges.ts'
import AutomationRecipientTags from './AutomationRecipientTags.vue'


const props = defineProps({ delivery: { type: Object as PropType<EmailDelivery>, required: true } })
const emit = defineEmits<{ resolved: []; close: []; dirty: [value: boolean]; saving: [value: boolean] }>()
const outcomes = reactive<Record<string, RecipientOutcome>>({})
const evidence = ref('')
const { isPending: saving, mutateAsync: resolve } = useMutation({
  mutationKey: ['automation', 'resolve-delivery'],
  mutationFn: (submitResolution: () => ReturnType<typeof resolveEmailDelivery>) => submitResolution(),
  retry: false,
}, queryClient)
const resolved = ref(false)
const error = ref('')
const active = ref(true)
const { data: audits, isFetching: auditLoading, error: auditError, refetch: loadAudit } = useQuery({
  queryKey: computed(() => ['automation', 'resolutions', props.delivery.delivery_id, active.value, resolved.value]),
  enabled: active,
  queryFn: ({ signal }) => listEmailDeliveryResolutions(props.delivery.delivery_id, { signal }),
  select: data => data.items,
}, queryClient)
const pendingRecipients = computed(() => props.delivery.recipients.filter(
  (address) => props.delivery.recipient_results[address]?.status !== 'accepted',
))
const dirty = computed(() => Boolean(evidence.value || Object.values(outcomes).some(Boolean)))
const canDiscard = useUnsavedChanges(
  computed(() => !resolved.value && dirty.value),
  '关闭将丢弃当前邮件核对结果和依据。',
  saving,
  { guardRoute: false },
)
const canSubmit = computed(() => props.delivery.status === 'unknown' && props.delivery.message_id
  && pendingRecipients.value.length > 0 && evidence.value.trim()
  && pendingRecipients.value.every((address) => ['accepted', 'not_accepted'].includes(outcomes[address])))
watch(dirty, value => emit('dirty', value), { flush: 'sync' })
watch(saving, value => emit('saving', value), { flush: 'sync' })
let mounted = true

async function submit() {
  const messageId = props.delivery.message_id
  if (saving.value || resolved.value || !canSubmit.value || !messageId) return
  error.value = ''
  try {
    const id = props.delivery.delivery_id
    const payload = {
      message_id: messageId,
      evidence_note: evidence.value.trim(),
      outcomes: pendingRecipients.value.map((recipient) => ({ recipient, outcome: outcomes[recipient] })),
    }
    await resolve(() => resolveEmailDelivery(id, payload))
    if (!mounted) return
    resolved.value = true
    if (active.value) {
      emit('dirty', false)
      emit('resolved')
    }
  } catch (caught) {
    const exception = toError(caught)
    if (mounted) error.value = exception.message
  }
}

async function close() {
  if (!await canDiscard()) return
  emit('close')
}
function outcomeText(status: string) {
  const labels: Record<string, string> = { accepted: '服务器已接收', not_accepted: '服务器未接收', unknown: '结果待核对', refused: '服务器拒收' }
  return labels[status] || status
}
onDeactivated(() => { active.value = false })
onActivated(() => {
  active.value = true
  if (resolved.value) { emit('dirty', false); emit('resolved') }
})
onUnmounted(() => { mounted = false; emit('dirty', false); emit('saving', false) })
</script>

<template>
  <section class="panel resolution-panel" aria-labelledby="resolution-title">
    <header><h2 id="resolution-title">邮件结果核对 · {{ delivery.schedule_name }}</h2><Button variant="outline" type="button" :disabled="saving" @click="close" :loading="saving">关闭</Button></header>
    <p>邮件主题：{{ delivery.subject }}</p>
    <AutomationRecipientTags :delivery="delivery" />
    <p class="message-id">Message-ID：{{ delivery.message_id || '无历史 Message-ID，无法核对提交' }}</p>
    <form v-if="delivery.status === 'unknown' && !resolved" @submit.prevent="submit">
      <p>请先按 Message-ID 核对邮件服务器记录，再选择每位收件人的结果。保存核对不会发送邮件；确认未接收后仍需单独手动重试。</p>
      <FieldSet :disabled="saving || !delivery.message_id">
        <FieldLegend>逐一确认服务器接收结果</FieldLegend>
        <Field v-for="address in pendingRecipients" :key="address" class="recipient-choice" v-slot="{ controlId }">
          <span :id="controlId" class="text-sm font-medium [overflow-wrap:anywhere]">{{ address }}<span class="sr-only"> 接收结果</span></span>
          <RadioGroup v-model="outcomes[address]" required :disabled="saving || !delivery.message_id" :aria-labelledby="controlId"
            class="flex flex-wrap gap-x-5 gap-y-1">
            <FieldLabel class="min-h-8 cursor-pointer whitespace-nowrap text-sm text-foreground">
              <RadioGroupItem value="accepted" />服务器已接收
            </FieldLabel>
            <FieldLabel class="min-h-8 cursor-pointer whitespace-nowrap text-sm text-foreground">
              <RadioGroupItem value="not_accepted" />服务器未接收
            </FieldLabel>
          </RadioGroup>
        </Field>
        <Field class="evidence-label" v-slot="{ controlId }">
          <FieldLabel :for="controlId">核对依据（例如服务器日志时间与记录编号）</FieldLabel>
          <Textarea :id="controlId" v-model="evidence" :disabled="saving || !delivery.message_id" name="verification_evidence" required :maxlength="1000" />
        </Field>
      </FieldSet>
      <FieldError v-if="error" class="resolution-error">{{ error }}。填写内容已保留；状态冲突时请关闭并刷新发送记录。</FieldError>
      <Button variant="outline" type="submit" :disabled="saving || !canSubmit">{{ saving ? '正在保存核对…' : '保存核对结果' }}</Button>
    </form>
    <p v-if="resolved" role="status">核对已保存。确认未接收的收件人仍需在发送记录中手动重试。</p>
    <h3>核对记录</h3>
    <p v-if="auditLoading" role="status">正在读取核对记录…</p>
    <p v-else-if="auditError" role="alert" class="resolution-error">{{ auditError.message }} <Button variant="outline" type="button" @click="loadAudit()">重新读取</Button></p>
    <p v-else-if="!audits?.length">暂无人工核对记录。</p>
    <Item v-for="item in audits" :key="item.resolution_id" as="article" size="sm" class="rounded-none border-0 border-t border-border px-0">
      <ItemContent class="min-w-0 [overflow-wrap:anywhere]">
        <ItemTitle>{{ item.actor_name }} · {{ formatChineseDateTime(item.created_at) }}</ItemTitle>
        <ItemDescription class="line-clamp-none text-pretty">{{ item.evidence_note }}</ItemDescription>
        <ul class="pl-5">
          <li v-for="(result, address) in item.after_results" :key="address">
            {{ address }}：{{ outcomeText(item.before_results?.[address]?.status || 'unknown') }} → {{ outcomeText(result.status) }}
          </li>
        </ul>
      </ItemContent>
    </Item>
  </section>
</template>

<style scoped>
.resolution-panel{padding:var(--space-5);margin-top:var(--space-4);color:var(--ink)}header{display:flex;align-items:center;justify-content:space-between;gap:var(--space-3)}h2{font-size:var(--font-section-title);margin:0}h3{font-size:var(--font-emphasis);margin-top:var(--space-6)}.message-id,p,li{font-size:var(--font-auxiliary);line-height:1.7;overflow-wrap:anywhere}fieldset{border:var(--border-width) solid var(--line);padding:var(--inset-compact);margin:var(--inset-compact) 0}legend{font-size:var(--font-control)}.recipient-choice{display:grid;grid-template-columns:minmax(0,1fr) minmax(var(--settings-field-min-width),1fr);align-items:center;gap:var(--space-3);margin-bottom:var(--space-3)}textarea{width:100%;box-sizing:border-box;min-height:var(--control-height);border:var(--border-width) solid var(--theme-border-color);background:rgb(var(--container-bg-color));color:var(--ink);padding:var(--space-2)}textarea{resize:vertical}.evidence-label [data-slot="field-label"]{display:block;font-size:var(--font-control);margin:var(--space-3) 0 var(--gap-compact)}.resolution-error{color:rgb(var(--error-color))}[data-slot="button"]{min-height:var(--control-height-md)}@media(max-width:560px){.resolution-panel{padding:var(--inset-compact)}.recipient-choice{grid-template-columns:1fr;gap:var(--gap-icon)}header{align-items:flex-start}}
</style>
