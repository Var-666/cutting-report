<script setup lang="ts">
import { Spinner } from '@/components/ui/spinner'
import { session } from '@/state/session'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel, FieldLegend, FieldSet } from '@/components/ui/field'
import { Plus, Trash2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Checkbox } from '@/components/ui/checkbox'
import { Skeleton } from '@/components/ui/skeleton'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { TagsInput, TagsInputInput, TagsInputItem, TagsInputItemDelete, TagsInputItemText } from '@/components/ui/tags-input'
import NumberField from '@/components/common/NumberField.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import { useConfirm } from '../composables/useConfirm.ts'
import { useAutomationConfiguration } from '../composables/useAutomationConfiguration'
import { useAutomationSchedules } from '../composables/useAutomationSchedules'
import { useAutomationDeliveries } from '../composables/useAutomationDeliveries'

import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import type { AutomationSchedule } from '../types/automation'

import { toError } from '../utils/errors'
import { computed, nextTick, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { listAutomationSchedules, setAutomationScheduleEnabled } from '../api/automation.ts'
import { deviceSelection } from '../state/devices.ts'
import AppIcon from '@/components/common/AppIcon.vue'
import AutomationTimelineCard from '../components/automation/AutomationTimelineCard.vue'
import AutomationScheduleCards from '../components/automation/AutomationScheduleCards.vue'
import AutomationRunDialog from '../components/automation/AutomationRunDialog.vue'
import AutomationDeliveryTable from '../components/automation/AutomationDeliveryTable.vue'
import EmailDeliveryResolution from '@/components/automation/EmailDeliveryResolution.vue'
import { useUnsavedChanges } from '../composables/useUnsavedChanges.ts'

const confirm = useConfirm()
const previewId = ref('')
onDeactivated(() => { previewId.value = '' })
const queryKey = ['automation', 'schedules']
const { data, error: scheduleReadError, isFetching: scheduleLoading } = useQuery({
  queryKey, shallow: true,
  queryFn: async ({ signal }) => (await listAutomationSchedules(signal)).items,
}, queryClient)
const schedules = computed(() => data.value ?? [])
const updatingScheduleIds = reactive(new Set<string>())
const scheduleSearch = ref('')
const appliedScheduleSearch = ref('')
const scheduleFilter = ref<'all' | 'enabled' | 'paused'>('all')
const highlightedScheduleId = ref('')
const enabledScheduleCount = computed(() => schedules.value.filter(item => item.enabled).length)
const pausedScheduleCount = computed(() => schedules.value.length - enabledScheduleCount.value)
function matchesFilter(item: AutomationSchedule) {
  return scheduleFilter.value === 'all' || item.enabled === (scheduleFilter.value === 'enabled')
}
function matchesSearch(item: AutomationSchedule) {
  return item.name.toLocaleLowerCase().includes(appliedScheduleSearch.value.toLocaleLowerCase())
}
const visibleSchedules = computed(() => schedules.value.filter(item => matchesFilter(item) && matchesSearch(item)))
function searchSchedules() { appliedScheduleSearch.value = scheduleSearch.value.trim() }
function clearScheduleSearch() { scheduleSearch.value = ''; appliedScheduleSearch.value = '' }
async function focusScheduleCard(id: string) {
  const schedule = schedules.value.find(item => item.schedule_id === id)
  if (!schedule) return
  if (!matchesFilter(schedule)) scheduleFilter.value = 'all'
  if (!matchesSearch(schedule)) clearScheduleSearch()
  highlightedScheduleId.value = id
  await nextTick()
  const target = document.querySelector(`[data-schedule-id="${CSS.escape(id)}"]`)
  if (target) target.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
const todayLabel = computed(() => new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'short',
}).format(new Date()))
let disposed = false
const isDisposed = () => disposed
const message = ref('')
const error = ref('')
const activePanel = ref<'configuration' | 'schedule' | null>(null)
const configurationDirty = ref(false)
const scheduleBaseline = ref('')
const {
  configurationLoading, configurationLoaded, configurationSaving, configurationMessage, configurationError,
  configuration, selectTls, selectSsl, loadConfiguration, submitConfiguration, resetConfiguration,
} = useAutomationConfiguration({ hasUnsavedChanges: configurationDirty, refresh: loadAll })
const {
  saving, editingId, form, executions, runningScheduleIds, cancellableScheduleIds, reportType, resetForm, scheduleError,
  editSchedule: fillSchedule, submit: saveSchedule, runNow, remove, restoreExecutions, cancelExecution,
  recipientInputVisible, recipientDraft, recipientError, addRecipient, removeRecipient, cancelRecipientInput,
} = useAutomationSchedules({ message, error, refresh: loadAll, confirm })
const {
  statusData, statusLoading, statusError, retryBlocked, deliveries, deliveryPage, deliveryTotal, deliveryLoading, deliveryReadError, selectedDelivery,
  deliverySearch, appliedDeliverySearch, searchDeliveries, clearDeliverySearch,
  resolutionDirty, resolutionSaving, pageCount, loadDeliveries, changeDeliveryPage, retry, dismiss: dismissDelivery,
  openDelivery, deliveryResolved, pauseDeliveries,
} = useAutomationDeliveries({ message, error, refresh: loadAll, isDisposed, confirm })
const loading = computed(() => scheduleLoading.value || statusLoading.value)
const readError = computed(() => statusError.value || scheduleReadError.value)
const status = computed(() => statusError.value ? undefined : statusData.value)

function onRecipientInput(event: Event) {
  recipientDraft.value = (event.target as HTMLInputElement).value
  recipientError.value = ''
}
const scheduleHasDraft = computed(() => activePanel.value === 'schedule'
  && (JSON.stringify(form) !== scheduleBaseline.value || Boolean(recipientDraft.value.trim())))
const hasUnsavedChanges = computed(() => configurationDirty.value || scheduleHasDraft.value)
const panelBusy = computed(() => saving.value || configurationSaving.value)
const canDiscard = useUnsavedChanges(
  computed(() => hasUnsavedChanges.value || resolutionDirty.value),
  '自动化配置或邮件核对中有未保存的修改，离开将丢弃这些内容。',
  computed(() => panelBusy.value || resolutionSaving.value),
)

async function openScheduleEditor(item?: AutomationSchedule) {
  const sameDraft = editingId.value === (item?.schedule_id ?? '')
  if (panelBusy.value || !await canDiscard(
    '切换任务将丢弃当前未保存的任务编辑。',
    !sameDraft && scheduleHasDraft.value,
  )) return
  if (!sameDraft || !scheduleHasDraft.value) {
    if (item) fillSchedule(item)
    else resetForm()
    scheduleBaseline.value = JSON.stringify(form)
  }
  activePanel.value = 'schedule'
}

async function submit() {
  if (await saveSchedule()) activePanel.value = null
}

function openConfigurationEditor() {
  if (!panelBusy.value) activePanel.value = 'configuration'
}

async function closePanel() {
  const panel = activePanel.value
  const changed = panel === 'schedule' ? scheduleHasDraft.value : configurationDirty.value
  if (!panel || !await canDiscard('关闭将丢弃当前表单中未保存的修改。', changed)) return
  if (panel === 'schedule') resetForm()
  else if (changed) resetConfiguration()
  activePanel.value = null
}

const { mutateAsync: toggle } = useMutation({
  mutationKey: ['automation', 'toggle'],
  mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => setAutomationScheduleEnabled(id, { enabled }),
}, queryClient)
async function toggleSchedule(item: AutomationSchedule) {
  const id = item.schedule_id
  if (updatingScheduleIds.has(id)) return
  updatingScheduleIds.add(id)
  const enabled = !item.enabled
  message.value = ''
  error.value = ''
  try {
    const saved = await toggle({ id, enabled })
    if (isDisposed()) return
    queryClient.setQueryData(queryKey, (current: typeof data.value) =>
      current?.map(schedule => schedule.schedule_id === id
        ? { ...schedule, enabled: saved.enabled, next_run_at: saved.next_run_at } : schedule))
    message.value = saved.enabled ? '定时任务已恢复' : '定时任务已暂停'
    await loadAll()
  } catch (caught) {
    if (!isDisposed()) error.value = toError(caught).message
  } finally {
    updatingScheduleIds.delete(id)
  }
}

const scheduleBlocker = computed(() => {
  if (readError.value) return '调度状态读取失败'
  if (!status.value) return loading.value ? '正在读取调度状态' : '调度状态未知'
  if (!status.value.automation_enabled) return '自动化调度已暂停'
  if (!status.value.smtp.enabled) return 'SMTP 发送已停用'
  if (!status.value.smtp.configured) return 'SMTP 待配置'
  return ''
})
const deliveryBlocker = computed(() => {
  if (deliveryReadError.value) return '投递记录读取失败'
  if (deliveryLoading.value || loading.value) return '正在更新投递状态'
  // The pause notice already includes the action for resuming scheduling.
  if (status.value && !status.value.automation_enabled) return '当前无待核对或失败邮件'
  return scheduleBlocker.value
})

const smtp = computed(() => {
  if (statusError.value) return { label: 'SMTP 状态未知', dot: 'var(--home-prof)', text: 'var(--muted-foreground)' }
  if (!status.value) return { label: loading.value ? '正在读取' : '状态未知', dot: 'var(--home-prof)', text: 'var(--muted-foreground)' }
  if (!status.value.smtp.enabled) return { label: '发送已停用', dot: 'var(--home-prof)', text: 'var(--home-prof-text)' }
  return status.value.smtp.configured
    ? { label: 'SMTP 已就绪', dot: 'var(--home-ok)', text: 'var(--foreground)' }
    : { label: 'SMTP 待配置', dot: 'var(--home-weld)', text: 'var(--home-weld-text)' }
})
const pageAttention = computed(() => deliveries.value.filter(item => item.status === 'failed' || item.status === 'unknown'))
const attentionSummary = computed(() => {
  const summary = status.value?.summary
  if (!summary || deliveryLoading.value || statusLoading.value) return null
  const count = summary.delivery_failed + summary.delivery_unknown
  return count < pageAttention.value.length ? null : count
})
const attentionTotal = computed(() => attentionSummary.value ?? pageAttention.value.length)
const hiddenAttentionCount = computed(() => Math.max(0, attentionTotal.value - pageAttention.value.length))
const reportLabels = { leadership: '领导报表', workshop: '车间报表', equipment: '设备报表', comprehensive: '生产综合报表' }
const isComprehensive = computed(() => reportType.value === 'comprehensive')
const deliveryLabels: Record<string, string> = {
  pending: '等待发送', sending: '发送中', retry_wait: '等待重试', analysis_wait: '等待分析生成', sent: 'SMTP 已接收', failed: '发送失败', unknown: '结果待核对', cancelled: '已取消',
}
const scheduleLabels: Record<string, string> = { ...deliveryLabels, queued: '等待生成报表', email_pending: deliveryLabels.pending }

watch(schedules, restoreExecutions, { immediate: true })
watch(readError, exception => { if (exception) error.value = exception.message })
async function loadAll() {
  if (isDisposed()) return
  error.value = ''
  await queryClient.cancelQueries({ queryKey })
  if (!isDisposed()) await Promise.all([queryClient.invalidateQueries({ queryKey }), loadDeliveries()])
}

onMounted(() => Promise.all([session.user?.role === 'admin' && loadConfiguration(), loadDeliveries()]))
onBeforeUnmount(() => {
  disposed = true
  pauseDeliveries()
})
</script>

<template>
  <div class="automation-page grid min-w-0 gap-6">
    <!-- Minimal Header (matches Homepage cadence; SMTP settings live cleanly in the right dock) -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-baseline gap-3">
        <h1 class="text-2xl font-semibold tracking-tight text-foreground">报表推送</h1>
        <span class="text-sm text-muted-foreground">{{ todayLabel }}</span>
      </div>
      <Button size="sm" class="bg-foreground text-background hover:bg-foreground/90" aria-haspopup="dialog" @click="openScheduleEditor()">
        <Plus class="size-3.5" />新建任务
      </Button>
    </header>

    <!-- Bento Row: Exact-coordinate 24h Swimlane + Actionable Delivery Triage -->
    <section class="grid min-w-0 grid-cols-1 items-stretch gap-4 lg:grid-cols-12" aria-label="报表推送概况" :aria-busy="loading">
      <AutomationTimelineCard
        class="lg:col-span-8"
        :schedules="schedules"
        :status="status"
        :blocker="scheduleBlocker"
        :loading="loading"
        :highlighted-id="highlightedScheduleId"
        @highlight="highlightedScheduleId = $event"
        @focus="focusScheduleCard"
      />

      <Card class="triage-card min-h-0 min-w-0 gap-[var(--surface-gap)] rounded-[var(--surface-radius)] p-[var(--surface-padding)] lg:col-span-4">
        <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-3">
          <div class="flex items-center justify-between gap-2">
            <div class="flex min-w-0 items-center gap-2">
              <h2 class="truncate text-sm font-semibold text-foreground">待处理投递</h2>
              <span
                v-if="attentionTotal > 0 || (!deliveryBlocker && !pageAttention.length)"
                class="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium tabular-nums"
                :style="attentionTotal > 0 ? { background: 'var(--home-err-soft)', color: 'var(--home-err-text)' } : { background: 'var(--home-cut-soft)', color: 'var(--home-ok-text)' }"
              >
                {{ attentionSummary === null ? '至少 ' : '' }}{{ attentionTotal }} 项
              </span>
            </div>
            <span class="shrink-0 text-xs text-muted-foreground">仅显示异常</span>
          </div>

          <div
            v-if="status && !status.automation_enabled"
            class="flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-xs"
            style="background: var(--home-weld-soft); color: var(--home-weld-text)"
            role="status"
          >
            <span class="font-medium">自动化调度已暂停</span>
            <Button variant="link" size="sm"
              type="button"
              v-if="session.user?.role === 'admin'" data-slot="inline-link"
              class="h-auto p-0 text-inherit underline"
              @click="openConfigurationEditor"
            >
              开启
            </Button>
          </div>

          <div v-if="(loading && !status) || (deliveryLoading && !deliveries.length)" class="space-y-2" role="status">
            <span class="sr-only">正在读取投递异常…</span>
            <Skeleton class="h-12 w-full rounded-xl" aria-hidden="true" />
            <Skeleton class="h-12 w-full rounded-xl" aria-hidden="true" />
          </div>

          <div
            v-else-if="!pageAttention.length && attentionTotal === 0"
            class="triage-empty flex flex-1 flex-col items-center justify-center rounded-xl px-4 py-5 text-center"
          >
            <span v-if="deliveryBlocker" class="text-xs font-medium text-muted-foreground">{{ deliveryBlocker }}</span>
            <span v-else class="text-xs font-medium" style="color: var(--home-ok-text)">当前无待核对或失败邮件</span>
          </div>

          <div v-else class="min-h-0 max-h-72 space-y-2 overflow-y-auto overscroll-contain lg:max-h-none" role="region" aria-label="投递异常列表" tabindex="0">
            <div
              v-for="item in pageAttention"
              :key="item.delivery_id"
              class="flex items-center justify-between gap-2.5 rounded-xl p-3"
              :style="{ background: item.status === 'failed' ? 'var(--home-err-soft)' : 'var(--home-weld-soft)' }"
            >
              <div class="min-w-0">
                <div class="flex items-center gap-1.5 truncate text-[13px] font-medium text-foreground">
                  <i
                    class="size-1.5 shrink-0 rounded-full"
                    :style="{ background: item.status === 'failed' ? 'var(--home-err)' : 'var(--home-weld)' }"
                    aria-hidden="true"
                  />
                  <span class="truncate">{{ item.schedule_name }}</span>
                </div>
                <div
                  class="mt-0.5 truncate text-xs"
                  :style="{ color: item.status === 'failed' ? 'var(--home-err-text)' : 'var(--home-weld-text)' }"
                  :title="item.last_error || ''"
                >
                  {{ item.last_error || (item.status === 'failed' ? '发送失败，可手动重发' : '结果未知，需核对送达情况') }}
                </div>
              </div>
              <div class="flex shrink-0 items-center gap-1">
                <Button
                  v-if="item.status === 'failed'"
                  size="xs"
                  variant="outline"
                  class="bg-card"
                  :disabled="retryBlocked"
                  @click="retry(item)"
                >
                  重发
                </Button>
                <Button
                  v-else
                  size="xs"
                  variant="outline"
                  class="bg-card"
                  @click="openDelivery(item)"
                >
                  核对
                </Button>
                <Button
                  v-if="item.status === 'failed' && session.user?.role === 'admin'"
                  size="icon-xs"
                  variant="ghost"
                  class="text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text)"
                  :aria-label="`删除投递异常：${item.schedule_name}`"
                  title="删除异常"
                  :disabled="retryBlocked"
                  @click="dismissDelivery(item)"
                >
                  <Trash2 class="size-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>
            <p v-if="deliveryReadError || statusError" class="px-1 text-xs text-muted-foreground">{{ deliveryBlocker }}</p>
            <p v-if="hiddenAttentionCount > 0 && !deliveryReadError" class="px-1 text-xs text-muted-foreground">
              {{ attentionSummary === null ? '本页另有' : '另有' }} {{ hiddenAttentionCount }} 项异常，可在下方记录中检索处理。
            </p>
          </div>
        </div>

        <footer class="flex items-center justify-between gap-2 border-t px-0 pb-0 pt-3 text-xs" style="border-color: var(--surface-edge)">
          <div class="flex min-w-0 items-center gap-2">
            <i class="size-2 shrink-0 rounded-full" :style="{ background: smtp.dot }" aria-hidden="true" />
            <span class="truncate" :style="{ color: smtp.text }" :title="status?.smtp?.configured ? `${status.smtp.host}:${status.smtp.port}` : undefined">
              {{ smtp.label }}<template v-if="status?.smtp?.configured"> · <span class="font-mono">:{{ status.smtp.port }}</span></template>
            </span>
          </div>
          <Button variant="link" size="sm"
            type="button"
            v-if="session.user?.role === 'admin'" data-slot="shortcut"
            class="h-auto p-0 text-inherit"
            aria-haspopup="dialog"
            @click="openConfigurationEditor"
          >
            参数 ↗
          </Button>
        </footer>
      </Card>
    </section>

    <FeedbackAlert v-if="message" severity="success">{{ message }}</FeedbackAlert>
    <FeedbackAlert v-if="error" severity="error">{{ error }}</FeedbackAlert>

    <AppSheet :model-value="activePanel === 'configuration'" width="var(--automation-drawer-width)" :dismiss-outside="false" :dismiss-escape="!configurationSaving"
      @update:model-value="shown => { if (!shown) closePanel() }" title="运行与邮件参数" :closable="!configurationSaving">
        <div v-if="configurationLoading" class="automation-empty" role="status"><Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取自动化配置…</div>
        <FeedbackAlert v-else-if="!configurationLoaded" severity="error">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span>{{ configurationError || '自动化配置读取失败' }}</span>
            <Button variant="outline" type="button" @click="loadConfiguration">重新读取</Button>
          </div>
        </FeedbackAlert>
        <form v-else id="automation-configuration-form" class="configuration-form" :inert="configurationSaving" @submit.prevent="submitConfiguration" @input.capture="configurationDirty = true" @change.capture="configurationDirty = true">
          <div class="configuration-notice">
            <AppIcon name="check" tone="muted" :size="18" />
            <span>保存后即时生效，适用于之后启动的任务和邮件。</span>
          </div>

          <div class="configuration-grid">
            <FieldSet class="configuration-card">
              <FieldLegend>任务引擎</FieldLegend>
              <FieldLabel class="setting-switch flex items-center gap-2"><Checkbox v-model="configuration.automation_enabled" name="automation_enabled" @update:model-value="configurationDirty = true"  /><span><strong>启用报表自动化</strong><small>关闭后保留计划，暂停自动执行</small></span></FieldLabel>
              <FieldGroup class="setting-fields two-columns">
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">计划扫描间隔（秒）</FieldLabel>
                  <NumberField :id="controlId" :aria-describedby="controlId + '-hint'" v-model="configuration.automation_scan_seconds" name="automation_scan_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="3600" :step="1" required @update:model-value="configurationDirty = true" />
                  <FieldDescription :id="controlId + '-hint'">建议 15 秒，范围 1–3600 秒</FieldDescription>
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">重试基准间隔（秒）</FieldLabel>
                  <NumberField :id="controlId" :aria-describedby="controlId + '-hint'" v-model="configuration.email_retry_base_seconds" name="email_retry_base_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="86400" :step="1" required @update:model-value="configurationDirty = true" />
                  <FieldDescription :id="controlId + '-hint'">后续重试间隔逐次延长</FieldDescription>
                </Field>
              </FieldGroup>
            </FieldSet>

            <FieldSet class="configuration-card smtp-configuration-card">
              <FieldLegend>SMTP 邮件服务</FieldLegend>
              <FieldLabel class="setting-switch flex items-center gap-2"><Checkbox v-model="configuration.smtp_enabled" name="smtp_enabled" @update:model-value="configurationDirty = true"  /><span><strong>启用 SMTP 发送</strong><small>关闭时仍可编辑并保存参数</small></span></FieldLabel>
              <FieldGroup class="setting-fields smtp-fields">
                <Field class="span-two" v-slot="{ controlId }">
                  <FieldLabel :for="controlId">SMTP 服务器</FieldLabel>
                  <Input :id="controlId" class="system-code" v-model.trim="configuration.smtp_host" name="smtp_host" autocomplete="off" spellcheck="false" :required="configuration.smtp_enabled" :maxlength="255" placeholder="例如：mail.example.com" aria-describedby="smtp-host-hint" /><small id="smtp-host-hint">填写服务器域名或 IP，不填 https:// 或网页路径。</small>
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">端口</FieldLabel>
                  <NumberField :id="controlId" class="system-code" v-model="configuration.smtp_port" name="smtp_port" inputmode="numeric" autocomplete="off" :min="1" :max="65535" required @update:model-value="configurationDirty = true" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">超时（秒）</FieldLabel>
                  <NumberField :id="controlId" v-model="configuration.smtp_timeout_seconds" name="smtp_timeout_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="300" :step="1" required @update:model-value="configurationDirty = true" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">登录账号</FieldLabel>
                  <Input :id="controlId" v-model.trim="configuration.smtp_username" name="smtp_username" :maxlength="255" autocomplete="username" spellcheck="false" placeholder="填写邮箱账号，免认证时可留空" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">登录密码</FieldLabel>
                  <ActionInput :id="controlId" v-model="configuration.smtp_password" name="smtp_password" type="password" :maxlength="256" autocomplete="new-password" :placeholder="configuration.smtp_password_configured ? '已配置，留空保留原密码' : '邮箱密码或客户端专用密码'" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">发件人邮箱</FieldLabel>
                  <Input :id="controlId" v-model.trim="configuration.smtp_from_email" name="smtp_from_email" inputmode="email" spellcheck="false" autocomplete="off" :required="configuration.smtp_enabled" :maxlength="320" placeholder="例如：reports@example.com" type="email" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">发件人名称</FieldLabel>
                  <Input :id="controlId" v-model.trim="configuration.smtp_from_name" name="smtp_from_name" autocomplete="off" :maxlength="100" placeholder="例如：切割生产智能产报系统" />
                </Field>
              </FieldGroup>
              <div class="security-options">
                <span>连接安全</span>
                <FieldLabel class="flex items-center gap-2"><Checkbox v-model="configuration.smtp_use_tls" name="smtp_use_tls" @update:model-value="selectTls(); configurationDirty = true"  />STARTTLS</FieldLabel>
                <FieldLabel class="flex items-center gap-2"><Checkbox v-model="configuration.smtp_use_ssl" name="smtp_use_ssl" @update:model-value="selectSsl(); configurationDirty = true"  />SSL/TLS</FieldLabel>
                <small>按邮箱管理员提供的方式选择；两项互斥，也可都不选。</small>
              </div>
            </FieldSet>
          </div>

        </form>
        <template v-if="configurationLoaded && !configurationLoading" #footer>
          <div class="drawer-footer">
            <FeedbackAlert v-if="configurationError" severity="error">{{ configurationError }}</FeedbackAlert>
            <FeedbackAlert v-if="configurationMessage && !configurationDirty" severity="success">{{ configurationMessage }}</FeedbackAlert>
            <div class="drawer-actions">
              <span>密码留空会保留已保存的密码。</span>
              <Button variant="outline" :disabled="configurationSaving" @click="closePanel">取消</Button>
              <Button type="submit" form="automation-configuration-form" :disabled="configurationSaving" :loading="configurationSaving">保存自动化参数</Button>
            </div>
          </div>
        </template>

    </AppSheet>

    <AppSheet :model-value="activePanel === 'schedule'" width="var(--automation-drawer-width)" :dismiss-outside="false" :dismiss-escape="!saving"
      @update:model-value="shown => { if (!shown) closePanel() }" :title="editingId ? '编辑定时任务' : '新建定时任务'" :closable="!saving">
        <form id="automation-schedule-form" class="automation-form" :inert="saving" @submit.prevent="submit">
          <FieldSet class="schedule-section">
            <FieldLegend>报表内容</FieldLegend>
            <FieldGroup class="automation-fields">
              <Field class="wide" v-slot="{ controlId }">
                <FieldLabel :for="controlId">任务名称</FieldLabel>
                <Input :id="controlId" v-model.trim="form.name" name="schedule_name" autocomplete="off" required :maxlength="80" />
              </Field>
              <Field v-slot="{ controlId }">
                <FieldLabel :for="controlId">{{ isComprehensive ? '归档设备' : '设备' }}</FieldLabel>
                <AppSelect :id="controlId" v-model="form.device_id" name="schedule_device" required><option v-for="item in deviceSelection.items.filter(item => !item.type || item.type === 'cutting')" :key="item.id" :value="item.id">{{ item.name }}</option></AppSelect><small v-if="isComprehensive">{{ form.query_window.layout === 'production' ? '综合报表统计已启用的切割设备与小组立焊接线。' : '综合报表统计所有已启用的切割设备。' }}</small><small v-else>计划固定使用此设备。</small>
              </Field>
              <Field v-slot="{ controlId }">
                <FieldLabel :for="controlId">报表类型</FieldLabel>
                <AppSelect :id="controlId" v-model="reportType" name="report_type"><option v-for="(label,key) in reportLabels" :key="key" :value="key">{{ label }}</option></AppSelect>
              </Field>
              <Field v-if="!isComprehensive" v-slot="{ controlId }">
                <FieldLabel :for="controlId">报表期间</FieldLabel>
                <AppSelect :id="controlId" v-model="form.report_period" name="report_period"><template v-if="form.report_type === 'leadership'"><option value="previous_month">上月</option><option value="current_month">本月</option></template><template v-else><option value="previous_day">前一日</option><option value="current_day">当日</option></template></AppSelect>
              </Field>
              <template v-if="isComprehensive">
                <Field class="wide" v-slot="{ controlId }">
                  <FieldLabel :for="controlId">报表版式</FieldLabel>
                  <AppSelect :id="controlId" v-model="form.query_window.layout" name="query_layout"><option value="standard">原版式</option><option value="production">切割与焊接新版式</option></AppSelect>
                </Field>
                <FieldDescription class="wide">查询区间中的“当日”指计划执行日。</FieldDescription>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">查询开始日</FieldLabel>
                  <AppSelect :id="controlId" v-model.number="form.query_window.start_day" name="query_start_day"><option :value="0">当日</option><option :value="-1">前一日</option></AppSelect>
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">查询开始时间</FieldLabel>
                  <Input :id="controlId" type="time" v-model="form.query_window.start_time" name="query_start_time" />
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">查询结束日</FieldLabel>
                  <AppSelect :id="controlId" v-model.number="form.query_window.end_day" name="query_end_day"><option :value="0">当日</option><option :value="-1">前一日</option></AppSelect>
                </Field>
                <Field v-slot="{ controlId }">
                  <FieldLabel :for="controlId">查询结束时间</FieldLabel>
                  <Input :id="controlId" type="time" v-model="form.query_window.end_time" name="query_end_time" />
                </Field>
              </template>
            </FieldGroup>
          </FieldSet>
          <FieldSet class="schedule-section">
            <FieldLegend>执行计划</FieldLegend>
            <FieldGroup class="automation-fields">
              <Field v-slot="{ controlId }">
                <FieldLabel :for="controlId">执行频率</FieldLabel>
                <AppSelect :id="controlId" v-model="form.frequency" name="frequency"><option value="daily">每日</option><option value="weekly">每周</option><option value="monthly">每月</option></AppSelect>
              </Field>
              <Field v-slot="{ controlId }">
                <FieldLabel :for="controlId">执行时间 <small>（24 小时制{{ form.run_time ? ` · ${form.run_time}` : '' }}）</small></FieldLabel>
                <Input :id="controlId" type="time" v-model="form.run_time" name="run_time" autocomplete="off" required />
              </Field>
              <Field v-if="form.frequency === 'weekly'" v-slot="{ controlId }">
                <FieldLabel :for="controlId">星期</FieldLabel>
                <AppSelect :id="controlId" v-model.number="form.weekday" name="weekday"><option v-for="(day,index) in ['一','二','三','四','五','六','日']" :key="day" :value="index + 1">星期{{ day }}</option></AppSelect>
              </Field>
              <Field v-if="form.frequency === 'monthly'" v-slot="{ controlId }">
                <FieldLabel :for="controlId">每月执行日</FieldLabel>
                <NumberField :id="controlId" v-model="form.month_day" name="month_day" inputmode="numeric" autocomplete="off" :min="1" :max="28" />
              </Field>
              <Field v-slot="{ controlId }">
                <FieldLabel :for="controlId">最大尝试次数</FieldLabel>
                <NumberField :id="controlId" v-model="form.max_attempts" name="max_attempts" inputmode="numeric" autocomplete="off" :min="1" :max="10" />
              </Field>
              <div class="schedule-enabled" :class="{ wide: form.frequency !== 'daily' }">
                <FieldLabel class="flex items-center gap-2"><Checkbox v-model="form.enabled" name="schedule_enabled" />启用定时任务</FieldLabel>
              </div>
            </FieldGroup>
          </FieldSet>
          <FieldSet class="schedule-section">
            <FieldLegend>邮件设置</FieldLegend>
            <FieldGroup class="automation-fields">
              <Field class="recipient-field wide" :data-invalid="!!recipientError" aria-labelledby="recipient-label">
                <div id="recipient-label" class="recipient-heading">收件人 <span>{{ form.recipients.length }} / 20</span></div>
                <TagsInput :model-value="form.recipients" :disabled="saving" delimiter="" :max="20" class="recipient-tags"
                  aria-labelledby="recipient-label" :aria-invalid="!!recipientError" @remove-tag="removeRecipient(String($event))">
                  <TagsInputItem v-for="address in form.recipients" :key="address" :value="address" :title="address" class="h-7 min-w-0 max-w-full">
                    <TagsInputItemText class="truncate" />
                    <TagsInputItemDelete :aria-label="'移除 ' + address" class="shrink-0 p-0.5 hover:bg-muted-foreground/15" />
                  </TagsInputItem>
                  <Button v-if="!recipientInputVisible" size="sm" variant="ghost" type="button"
                    :disabled="saving || form.recipients.length >= 20" @click="recipientInputVisible = true"><Plus />添加邮箱</Button>
                  <template v-else>
                    <TagsInputInput :value="recipientDraft" auto-focus class="h-8 min-w-40" data-slot="recipient-input"
                      placeholder="例如：manager@example.com" name="recipient" inputmode="email" :spellcheck="false"
                      aria-label="收件人邮箱" :aria-invalid="!!recipientError" :aria-describedby="recipientError ? 'recipient-error' : 'recipient-hint'"
                      @input="onRecipientInput" @keydown.enter.prevent="!$event.isComposing && addRecipient()" @keydown.esc.stop.prevent="cancelRecipientInput" />
                    <Button variant="outline" size="sm" type="button" :disabled="saving" @click="addRecipient">添加</Button>
                    <Button variant="ghost" size="sm" type="button" :disabled="saving" @click="cancelRecipientInput">取消</Button>
                  </template>
                </TagsInput>
                <FieldDescription v-if="recipientInputVisible && !recipientError" id="recipient-hint">可一次添加多个邮箱，用逗号或分号分隔。</FieldDescription>
                <FieldError v-if="recipientError" id="recipient-error">{{ recipientError }}</FieldError>
              </Field>
              <Field class="wide" v-slot="{ controlId }">
                <FieldLabel :for="controlId">邮件主题</FieldLabel>
                <Input :id="controlId" :aria-describedby="controlId + '-hint'" v-model.trim="form.subject_template" name="subject_template" autocomplete="off" required />
                <FieldDescription :id="controlId + '-hint'">可用：{report_name}、{report_type}、{report_date}</FieldDescription>
              </Field>
              <Field class="wide" v-slot="{ controlId }">
                <FieldLabel :for="controlId">邮件正文</FieldLabel>
                <Textarea :id="controlId" :aria-describedby="controlId + '-hint'" v-model="form.message_body" name="message_body" :maxlength="4000" />
                <FieldDescription :id="controlId + '-hint'">可选，填写的文字显示在报表前面。</FieldDescription>
              </Field>
              <div class="automation-switches wide">
                <FieldLabel class="flex items-center gap-2"><Checkbox v-model="form.attach_report" name="attach_report" />附加 HTML 报表</FieldLabel>
              </div>
            </FieldGroup>
          </FieldSet>
        </form>
        <template #footer>
          <div class="drawer-footer">
            <FeedbackAlert v-if="scheduleError" severity="error">{{ scheduleError }}</FeedbackAlert>
            <div class="drawer-actions">
              <span>邮件发送失败时会单独重试。</span>
              <div>
                <Button variant="outline" :disabled="saving" @click="closePanel">取消</Button>
                <Button type="submit" form="automation-schedule-form" :disabled="saving" :loading="saving">{{ editingId ? '保存修改' : '创建任务' }}</Button>
              </div>
            </div>
          </div>
        </template>

    </AppSheet>

    <!-- Schedules placed directly on neutral canvas (no outer white box wrapper) -->
    <section class="grid min-w-0 gap-4" aria-labelledby="automation-schedules-title">
      <h2 id="automation-schedules-title" class="sr-only">定时任务</h2>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <ToggleGroup type="single" :model-value="scheduleFilter" size="sm" :spacing="0.5" class="schedule-filter inline-flex flex-wrap items-center gap-0.5 rounded-lg p-1" aria-label="按启用状态筛选">
          <ToggleGroupItem value="all" @click="scheduleFilter = 'all'">
            全部 <span class="ml-1 tabular-nums opacity-60">{{ schedules.length }}</span>
          </ToggleGroupItem>
          <ToggleGroupItem value="enabled" @click="scheduleFilter = 'enabled'">
            启用 <span class="ml-1 tabular-nums opacity-60">{{ enabledScheduleCount }}</span>
          </ToggleGroupItem>
          <ToggleGroupItem value="paused" @click="scheduleFilter = 'paused'">
            暂停 <span class="ml-1 tabular-nums opacity-60">{{ pausedScheduleCount }}</span>
          </ToggleGroupItem>
        </ToggleGroup>

        <form class="automation-search" role="search" aria-label="定时任务检索" @submit.prevent="searchSchedules">
          <ActionInput v-model="scheduleSearch" :maxlength="200" placeholder="检索任务名称" aria-label="任务名称关键词" @clear="clearScheduleSearch" />
          <Button size="sm" :variant="scheduleSearch.trim() === appliedScheduleSearch ? 'outline' : 'default'" type="submit">
            检索
          </Button>
        </form>
      </div>

      <div v-if="loading && !schedules.length" class="empty rounded-[var(--surface-radius)] border border-border/60 bg-card" role="status"><Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取定时任务…</div>
      <FeedbackAlert v-else-if="readError && (!data || !statusData)" severity="error">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span>定时任务暂时无法读取。</span>
          <Button variant="outline" type="button" @click="loadAll">重新读取</Button>
        </div>
      </FeedbackAlert>
      <AutomationScheduleCards
        v-else
        :schedules="visibleSchedules"
        :blocker="scheduleBlocker"
        :searching="!!appliedScheduleSearch || scheduleFilter !== 'all'"
        :executions="executions"
        :running-schedule-ids="runningScheduleIds"
        :cancellable-schedule-ids="cancellableScheduleIds"
        :report-labels="reportLabels"
        :schedule-labels="scheduleLabels"
        :updating-schedule-ids="updatingScheduleIds"
        :highlighted-id="highlightedScheduleId"
        @highlight="highlightedScheduleId = $event"
        @run="previewId = $event.schedule_id"
        @cancel="cancelExecution"
        @edit="openScheduleEditor"
        @toggle="toggleSchedule"
        @remove="remove"
      />
    </section>

    <AutomationRunDialog
      v-if="previewId"
      :key="previewId"
      :schedule-id="previewId"
      :report-labels="reportLabels"
      :running="runningScheduleIds.includes(previewId)"
      @close="previewId = ''"
      @confirm="runNow"
    />

    <!-- Single flat surface card for delivery log table (no trailing 操作 column) -->
    <Card class="delivery-card min-w-0 gap-0 overflow-hidden rounded-[var(--surface-radius)] p-0" aria-labelledby="automation-deliveries-title">
      <header class="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3.5 sm:px-5" style="border-color: var(--surface-edge)">
        <div class="flex items-baseline gap-2.5">
          <h2 id="automation-deliveries-title" class="text-sm font-semibold text-foreground">发送记录</h2>
          <span v-if="deliveryTotal > 0" class="text-xs text-muted-foreground tabular-nums">共 {{ deliveryTotal }} 条</span>
        </div>
        <form class="automation-search" role="search" aria-label="邮件发送记录检索" @submit.prevent="searchDeliveries">
          <ActionInput v-model="deliverySearch" :maxlength="200" placeholder="任务名、邮件主题或收件人" aria-label="邮件记录关键词" @clear="clearDeliverySearch" />
          <Button size="sm" :variant="deliverySearch.trim() === appliedDeliverySearch ? 'outline' : 'default'" type="submit" :loading="deliveryLoading">
            检索
          </Button>
        </form>
      </header>

      <div v-if="deliveryLoading && !deliveries.length" class="empty" role="status"><Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取邮件发送记录…</div>
      <FeedbackAlert v-else-if="deliveryReadError && !deliveries.length" severity="error">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span>邮件发送记录暂时无法读取。</span>
          <Button variant="outline" type="button" @click="loadAll">重新读取</Button>
        </div>
      </FeedbackAlert>
      <div v-else class="delivery-table-wrap">
        <AutomationDeliveryTable
          :deliveries="deliveries"
          :searching="!!appliedDeliverySearch"
          :delivery-total="deliveryTotal"
          :delivery-page="deliveryPage"
          :delivery-loading="deliveryLoading"
          :retry-blocked="retryBlocked"
          :paginate="deliveryTotal > 0"
          :delivery-labels="deliveryLabels"
          @page="changeDeliveryPage"
          @retry="retry"
          @open="openDelivery"
        />
      </div>
    </Card>
    <EmailDeliveryResolution v-if="selectedDelivery" :key="selectedDelivery.delivery_id" :delivery="selectedDelivery" @dirty="resolutionDirty = $event" @saving="resolutionSaving = $event" @resolved="deliveryResolved" @close="selectedDelivery = null; resolutionDirty = false" />
  </div>
</template>

<style scoped>
.triage-card {
  padding: clamp(20px, 1.45cqi, 26px);
  box-shadow: var(--surface-shadow);
}
@media (min-width: 64rem) {
  .triage-card { contain: size; min-height: 272px; }
}
.automation-search { display:flex; align-items:center; gap:var(--space-2); min-width:0; }
.automation-search :deep([data-slot="input-group"]) { width:clamp(240px, 17cqi, 320px); max-width:100%; min-width:0; height:32px; font-size:13px; }
.triage-empty {
  background: var(--surface-subtle);
  border: 1px solid var(--surface-inset-border);
}
.delivery-card {
  box-shadow: var(--surface-shadow);
}
.schedule-filter {
  background: var(--surface-inset);
}
.schedule-filter :deep([data-slot="toggle-group-item"]) {
  height: 28px;
  padding-inline: 10px;
  font-size: 12px;
  color: var(--muted-foreground);
}
.schedule-filter :deep([data-slot="toggle-group-item"][data-state="on"]) {
  background: light-dark(var(--card), rgb(255 255 255 / .12));
  color: var(--foreground);
  font-weight: 500;
  box-shadow: var(--surface-selected-shadow);
}
.delivery-table-wrap { min-width:0; }
.delivery-table-wrap :deep(.app-report-pagination) { padding:var(--space-3) var(--space-4); border-top:1px solid var(--surface-edge); }
.automation-search :deep([data-slot="button"]) { flex-shrink:0; }
.automation-search :deep(span) { font-size:inherit; font-weight:inherit; color:inherit; }

.configuration-form, .automation-form, .configuration-grid { display:grid; gap:var(--space-4); }
.configuration-notice {
  display:flex; align-items:center; padding:var(--space-3); border-radius:var(--card-radius);
  color:var(--text-color-2); font-size:var(--font-auxiliary);
}
.configuration-notice { gap:var(--space-2); }
.configuration-notice .app-icon { flex:0 0 auto; }
.configuration-card { min-width:0; margin:0; padding:0; border:0; }
.configuration-card legend { margin-bottom:var(--space-3); padding:0; font-size:var(--font-section-title); font-weight:600; }
.smtp-configuration-card { padding-top:var(--space-3); border-top:var(--border-width) solid var(--surface-edge); }
.setting-switch {
  display:flex; align-items:center; gap:var(--space-2); width:100%; margin-bottom:var(--space-3); padding:var(--space-3);
  border-radius:var(--card-radius); background:color-mix(in srgb,var(--muted) 60%,transparent);
}
.setting-switch strong, .setting-switch small { display:block; font-size:var(--font-auxiliary); }
.setting-switch small { margin-top:var(--space-1); color:var(--text-color-3); }
.setting-fields, .automation-fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--space-3); }
.setting-fields .span-two, .automation-form .wide { grid-column:1 / -1; }
.recipient-heading {
  color:var(--muted-foreground); font-size:var(--font-auxiliary); font-weight:500;
}
.setting-fields small, .automation-form small, .security-options small, .drawer-actions > span {
  color:var(--text-color-3); font-size:var(--font-auxiliary); line-height:1.6; overflow-wrap:anywhere;
}
.security-options {
  display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2) var(--space-3); margin-top:var(--space-3);
  padding-top:var(--space-3); border-top:var(--border-width) solid var(--theme-divider-color);
  color:var(--text-color-2); font-size:var(--font-auxiliary);
}
.security-options > span { font-weight:500; }
.security-options small { flex-basis:100%; }
.drawer-footer { display:grid; width:100%; min-width:0; gap:var(--space-2); }
.drawer-actions, .drawer-actions > div { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); }
.drawer-actions { justify-content:space-between; }
.drawer-actions > span { flex:1 1 180px; }
.drawer-actions [data-slot="button"] { min-height:var(--control-height-md); }
.drawer-actions > [data-slot="button"], .drawer-actions > div { margin-inline-start:auto; }
.recipient-field { min-width:0; }
.recipient-heading { display:flex; justify-content:space-between; }
.recipient-heading > span { color:var(--text-color-3); font-weight:400; }
.recipient-tags { max-height:160px; overflow-y:auto; }
.recipient-tags :deep([data-slot="recipient-input"]:focus) { outline:none; }
.automation-form { gap:var(--space-6); }
.schedule-section { margin:0; padding:0; min-width:0; border:0; }
.schedule-section + .schedule-section legend { width:100%; border-top:1px solid var(--surface-edge); padding-top:var(--space-4); }
.schedule-section legend { margin-bottom:var(--space-3); font-size:var(--font-section-title); font-weight:600; color:var(--text-color-1); }
.schedule-section .automation-fields { column-gap:var(--space-4); }
.schedule-enabled,.automation-switches { display:flex; align-items:center; color:var(--text-color-2); font-size:var(--font-body); }
.schedule-enabled { align-self:end; min-height:var(--control-height-md); }
.automation-empty, .automation-page .empty { padding:var(--space-6) var(--space-4); color:var(--text-color-3); font-size:var(--font-auxiliary); text-align:center; }
@media (max-width: 760px) {
  .automation-search { width:100%; }
  .automation-search :deep([data-slot="input-group"]) { flex:1; width:auto; }
}
@media (max-width: 500px) {
  .setting-fields, .automation-fields { grid-template-columns:minmax(0,1fr); }
  .drawer-actions > span { flex-basis:100%; }
}
</style>
