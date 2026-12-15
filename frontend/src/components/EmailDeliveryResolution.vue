<script setup lang="ts">
import type { PropType } from 'vue'
import type { EmailDelivery, EmailResolution, RecipientOutcome } from '../types/automation'

import { toError } from '../utils/errors'

import { computed, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { listEmailDeliveryResolutions, resolveEmailDelivery } from '../api/automation.ts'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { useUnsavedChanges } from '../composables/useUnsavedChanges.ts'
import AutomationRecipientTags from './automation/AutomationRecipientTags.vue'


const props = defineProps({ delivery: { type: Object as PropType<EmailDelivery>, required: true } })
const emit = defineEmits<{ resolved: []; close: []; dirty: [value: boolean]; saving: [value: boolean] }>()
const outcomes = reactive<Record<string, RecipientOutcome>>({})
const evidence = ref('')
const saving = ref(false)
const resolved = ref(false)
const error = ref('')
const audits = ref<EmailResolution[]>([])
const auditLoading = ref(false)
const auditError = ref('')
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
let active = true
let mounted = true
let auditController: AbortController | undefined
let auditGeneration = 0

async function loadAudit() {
  const generation = ++auditGeneration
  auditController?.abort()
  auditController = new AbortController()
  auditLoading.value = true
  auditError.value = ''
  try {
    const response = await listEmailDeliveryResolutions(props.delivery.delivery_id, { signal: auditController.signal })
    if (active && generation === auditGeneration) audits.value = response.items
  } catch (caught) {
    const exception = toError(caught)
    if (active && generation === auditGeneration && exception.name !== 'AbortError') auditError.value = exception.message
  } finally {
    if (active && generation === auditGeneration) auditLoading.value = false
  }
}

async function submit() {
  const messageId = props.delivery.message_id
  if (saving.value || resolved.value || !canSubmit.value || !messageId) return
  saving.value = true
  error.value = ''
  try {
    await resolveEmailDelivery(props.delivery.delivery_id, {
      message_id: messageId,
      evidence_note: evidence.value.trim(),
      outcomes: pendingRecipients.value.map((recipient) => ({ recipient, outcome: outcomes[recipient] })),
    })
    if (!mounted) return
    resolved.value = true
    if (active) {
      emit('dirty', false)
      emit('resolved')
      await loadAudit()
    }
  } catch (caught) {
    const exception = toError(caught)
    if (mounted) error.value = exception.message
  } finally {
    if (mounted) saving.value = false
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
onMounted(loadAudit)
onDeactivated(() => { active = false; auditController?.abort() })
onActivated(() => {
  if (!active) {
    active = true
    if (resolved.value) { emit('dirty', false); emit('resolved') }
    return loadAudit()
  }
})
onUnmounted(() => { mounted = false; active = false; auditController?.abort(); emit('dirty', false); emit('saving', false) })
</script>

<template>
  <section class="panel resolution-panel" aria-labelledby="resolution-title">
    <header><h2 id="resolution-title">邮件结果核对 · {{ delivery.schedule_name }}</h2><NButton attr-type="button" :disabled="saving" @click="close" :loading="saving">关闭</NButton></header>
    <p>邮件主题：{{ delivery.subject }}</p>
    <AutomationRecipientTags :delivery="delivery" />
    <p class="message-id">Message-ID：{{ delivery.message_id || '无历史 Message-ID，无法核对提交' }}</p>
    <form v-if="delivery.status === 'unknown' && !resolved" @submit.prevent="submit">
      <p>请先按 Message-ID 核对邮件服务器记录，再选择每位收件人的结果。保存核对不会发送邮件；确认未接收后仍需单独手动重试。</p>
      <fieldset :disabled="saving || !delivery.message_id">
        <legend>逐一确认服务器接收结果</legend>
        <label v-for="address in pendingRecipients" :key="address" class="recipient-choice">
          <span>{{ address }}</span>
          <AppSelect v-model="outcomes[address]" required :disabled="saving || !delivery.message_id" :aria-label="`${address} 接收结果`">
            <option value="" disabled>请选择核对结果</option><option value="accepted">服务器已接收</option><option value="not_accepted">服务器未接收</option>
          </AppSelect>
        </label>
        <label class="evidence-label"><span>核对依据（例如服务器日志时间与记录编号）</span><NInput v-model:value="evidence" type="textarea" :disabled="saving || !delivery.message_id" :input-props="{ name: 'verification_evidence', required: true }" :maxlength="1000" :autosize="{ minRows: 3, maxRows: 8 }" show-count /></label>
      </fieldset>
      <p v-if="error" role="alert" class="resolution-error">{{ error }}。填写内容已保留；状态冲突时请关闭并刷新发送记录。</p>
      <NButton attr-type="submit" :disabled="saving || !canSubmit">{{ saving ? '正在保存核对…' : '保存核对结果' }}</NButton>
    </form>
    <p v-if="resolved" role="status">核对已保存。确认未接收的收件人仍需在发送记录中手动重试。</p>
    <h3>核对记录</h3>
    <p v-if="auditLoading" role="status">正在读取核对记录…</p>
    <p v-else-if="auditError" role="alert" class="resolution-error">{{ auditError }} <NButton attr-type="button" @click="loadAudit">重新读取</NButton></p>
    <p v-else-if="!audits.length">暂无人工核对记录。</p>
    <article v-for="item in audits" :key="item.resolution_id" class="resolution-audit">
      <strong>{{ item.actor_name }} · {{ formatChineseDateTime(item.created_at) }}</strong>
      <p>{{ item.evidence_note }}</p>
      <ul><li v-for="(result, address) in item.after_results" :key="address">{{ address }}：{{ outcomeText(item.before_results?.[address]?.status || 'unknown') }} → {{ outcomeText(result.status) }}</li></ul>
    </article>
  </section>
</template>

<style scoped>
.resolution-panel{padding:var(--space-5);margin-top:var(--space-4);color:var(--ink)}header{display:flex;align-items:center;justify-content:space-between;gap:var(--space-3)}h2{font-size:var(--font-section-title);margin:0}h3{font-size:var(--font-emphasis);margin-top:var(--space-6)}.message-id,p,li{font-size:var(--font-auxiliary);line-height:1.7;overflow-wrap:anywhere}fieldset{border:var(--border-width) solid var(--line);padding:var(--inset-compact);margin:var(--inset-compact) 0}legend{font-size:var(--font-control)}.recipient-choice{display:grid;grid-template-columns:minmax(0,1fr) minmax(var(--settings-field-min-width),1fr);align-items:center;gap:var(--space-3);margin-bottom:var(--space-3)}.recipient-choice span{overflow-wrap:anywhere;font-size:var(--font-control)}select,textarea{width:100%;box-sizing:border-box;min-height:var(--control-height);border:var(--border-width) solid var(--theme-border-color);background:rgb(var(--container-bg-color));color:var(--ink);padding:var(--space-2)}textarea{resize:vertical}.evidence-label span{display:block;font-size:var(--font-control);margin:var(--space-3) 0 var(--gap-compact)}.resolution-error{color:rgb(var(--error-color))}.resolution-audit{border-top:var(--border-width) solid var(--line);padding:var(--space-3) 0}.resolution-audit strong{font-size:var(--font-auxiliary)}.resolution-audit ul{padding-left:var(--space-5)}button{min-height:var(--control-height-md)}@media(max-width:560px){.resolution-panel{padding:var(--inset-compact)}.recipient-choice{grid-template-columns:1fr;gap:var(--gap-icon)}header{align-items:flex-start}}
</style>
