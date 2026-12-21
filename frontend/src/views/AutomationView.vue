<script setup lang="ts">
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import { MailCheck, Plus, Search } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Checkbox } from '@/components/ui/checkbox'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import StatusBadge from '@/components/common/StatusBadge.vue'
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
import { computed, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { getAutomationStatus, listAutomationSchedules, setAutomationScheduleEnabled } from '../api/automation.ts'
import { deviceSelection } from '../state/devices.ts'
import HomeKpiCard from '@/components/home/HomeKpiCard.vue'
import AppIcon from '@/components/common/AppIcon.vue'
import AutomationScheduleCards from '../components/automation/AutomationScheduleCards.vue'
import AutomationRunDialog from '../components/automation/AutomationRunDialog.vue'
import AutomationDeliveryTable from '../components/automation/AutomationDeliveryTable.vue'
import EmailDeliveryResolution from '@/components/automation/EmailDeliveryResolution.vue'
import { useUnsavedChanges } from '../composables/useUnsavedChanges.ts'

const confirm = useConfirm()
const previewId = ref('')
onDeactivated(() => { previewId.value = '' })
const queryKey = ['automation', 'overview']
const { data, error: readError, isFetching: loading } = useQuery({
  queryKey, shallow: true,
  queryFn: async ({ signal }) => {
    const [status, schedules] = await Promise.all([getAutomationStatus(signal), listAutomationSchedules(signal)])
    return { status, schedules: schedules.items }
  },
}, queryClient)
const status = computed(() => data.value?.status)
const schedules = computed(() => data.value?.schedules ?? [])
const updatingScheduleIds = reactive(new Set<string>())
const scheduleSearch = ref('')
const appliedScheduleSearch = ref('')
const visibleSchedules = computed(() => schedules.value.filter(item => item.name.toLocaleLowerCase().includes(appliedScheduleSearch.value.toLocaleLowerCase())))
function searchSchedules() { appliedScheduleSearch.value = scheduleSearch.value.trim() }
function clearScheduleSearch() { scheduleSearch.value = ''; appliedScheduleSearch.value = '' }
let disposed = false
const isDisposed = () => disposed
const message = ref('')
const error = ref('')
const activePanel = ref<'configuration' | 'schedule' | null>(null)
const configurationDirty = ref(false)
const scheduleDirty = ref(false)
const {
  configurationLoading, configurationLoaded, configurationSaving, configurationMessage, configurationError,
  configuration, selectTls, selectSsl, loadConfiguration, submitConfiguration, resetConfiguration,
} = useAutomationConfiguration({ hasUnsavedChanges: configurationDirty, refresh: loadAll })
const {
  saving, editingId, form, executions, runningScheduleIds, cancellableScheduleIds, reportType, resetForm, scheduleError,
  editSchedule: fillSchedule, submit: saveSchedule, runNow, remove, restoreExecutions, cancelExecution,
  recipientInputVisible, recipientDraft, recipientError, addRecipient, removeRecipient, cancelRecipientInput,
} = useAutomationSchedules({ hasUnsavedChanges: scheduleDirty, message, error, refresh: loadAll, confirm })
const {
  deliveries, deliveryPage, deliveryTotal, deliveryLoading, selectedDelivery,
  deliverySearch, appliedDeliverySearch, searchDeliveries, clearDeliverySearch,
  resolutionDirty, resolutionSaving, pageCount, loadDeliveries, changeDeliveryPage, retry,
  openDelivery, deliveryResolved, pauseDeliveries,
} = useAutomationDeliveries({ message, error, refresh: loadAll, isDisposed, confirm })
const scheduleHasDraft = computed(() => scheduleDirty.value || Boolean(recipientDraft.value.trim()))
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
    queryClient.setQueryData(queryKey, (current: typeof data.value) => current && ({
      ...current, schedules: current.schedules.map(schedule => schedule.schedule_id === id
        ? { ...schedule, enabled: saved.enabled, next_run_at: saved.next_run_at } : schedule),
    }))
    message.value = saved.enabled ? '定时任务已恢复' : '定时任务已暂停'
    await loadAll()
  } catch (caught) {
    if (!isDisposed()) error.value = toError(caught).message
  } finally {
    updatingScheduleIds.delete(id)
  }
}

const smtp = computed(() => {
  if (!status.value) return { label: loading.value ? '正在读取' : '状态未知', type: 'default' as const }
  if (!status.value.smtp.enabled) return { label: '发送已停用', type: 'default' as const }
  return status.value.smtp.configured
    ? { label: '已配置', type: 'success' as const }
    : { label: '待配置', type: 'warning' as const }
})
const metrics = computed(() => {
  const summary = status.value?.summary
  return [
    { title: '已启用计划', value: summary?.schedule_enabled, icon: 'calendar', color: 'rgb(var(--info-color))' },
    { title: '等待 / 重试', value: summary?.delivery_pending, icon: 'clock', color: 'rgb(var(--warning-color))' },
    { title: 'SMTP 已接收', value: summary?.delivery_sent, icon: 'send', color: 'rgb(var(--success-color))' },
    { title: '失败 / 待核对', value: summary && `${summary.delivery_failed} / ${summary.delivery_unknown}`, icon: 'alert', color: 'rgb(var(--error-color))' },
  ]
})
const reportLabels = { leadership: '领导报表', workshop: '车间报表', equipment: '设备报表', comprehensive: '生产综合报表' }
const isComprehensive = computed(() => reportType.value === 'comprehensive')
const deliveryLabels: Record<string, string> = {
  pending: '等待发送', sending: '发送中', retry_wait: '等待重试', analysis_wait: '等待分析生成', sent: 'SMTP 已接收', failed: '发送失败', unknown: '结果待核对', cancelled: '已取消',
}
const scheduleLabels: Record<string, string> = { ...deliveryLabels, queued: '等待生成报表' }

watch(schedules, restoreExecutions, { immediate: true })
watch(readError, exception => { if (exception) error.value = exception.message })
async function loadAll() {
  if (isDisposed()) return
  error.value = ''
  await queryClient.cancelQueries({ queryKey })
  if (!isDisposed()) await Promise.all([queryClient.invalidateQueries({ queryKey }), loadDeliveries()])
}

onMounted(() => Promise.all([loadConfiguration(), loadDeliveries()]))
onBeforeUnmount(() => {
  disposed = true
  pauseDeliveries()
})
</script>

<template>
  <div class="automation-page management-page">
    <ManagementPageHero title="报表推送" :icon="MailCheck">
      <template #status>
        <StatusBadge :severity="smtp.type">SMTP {{ smtp.label }}</StatusBadge>
        <span v-if="status?.smtp?.configured" class="smtp-address system-code">{{ status.smtp.host }}:{{ status.smtp.port }}</span>
        <StatusBadge v-if="status && !status.automation_enabled" severity="warning">自动化已暂停</StatusBadge>
      </template>
      <template #actions>
        <Button size="sm" variant="outline" aria-haspopup="dialog" @click="openConfigurationEditor">
          <AppIcon name="settings" tone="current" />运行与邮件参数
        </Button>
        <Button size="sm" aria-haspopup="dialog" @click="openScheduleEditor()">
          <Plus />新建定时任务
        </Button>
      </template>
    </ManagementPageHero>

    <section class="report-kpi-grid automation-overview" aria-label="报表推送概况" :aria-busy="loading">
      <HomeKpiCard v-for="metric in metrics" :key="metric.title" v-bind="metric" variant="report"
        :value="metric.value ?? null" :loading="loading && !status" trend-label="" />
    </section>

    <FeedbackAlert v-if="message" severity="success" role="status">{{ message }}</FeedbackAlert>
    <FeedbackAlert v-if="error" severity="error" role="alert">{{ error }}</FeedbackAlert>

    <AppSheet :model-value="activePanel === 'configuration'" width="var(--automation-drawer-width)" :dismiss-outside="false" :dismiss-escape="!configurationSaving"
      @update:model-value="shown => { if (!shown) closePanel() }" title="运行与邮件参数" :closable="!configurationSaving">
        <div v-if="configurationLoading" class="automation-empty" role="status">正在读取自动化配置…</div>
        <div v-else-if="!configurationLoaded" class="configuration-load-error" role="alert">
          <span>{{ configurationError || '自动化配置读取失败' }}</span>
          <Button variant="outline" type="button" @click="loadConfiguration">重新读取</Button>
        </div>
        <form v-else id="automation-configuration-form" class="configuration-form" :inert="configurationSaving" @submit.prevent="submitConfiguration" @input.capture="configurationDirty = true" @change.capture="configurationDirty = true">
          <div class="configuration-notice">
            <AppIcon name="check" tone="muted" :size="18" />
            <span>保存后即时生效，适用于之后启动的任务和邮件。</span>
          </div>

          <div class="configuration-grid">
            <fieldset class="configuration-card">
              <legend>任务引擎</legend>
              <label class="setting-switch flex items-center gap-2"><Checkbox v-model="configuration.automation_enabled" name="automation_enabled" @update:model-value="configurationDirty = true"  /><span><strong>启用报表自动化</strong><small>关闭后保留计划，暂停自动执行</small></span></label>
              <div class="setting-fields two-columns">
                <label><span>计划扫描间隔（秒）</span><NumberField v-model="configuration.automation_scan_seconds" name="automation_scan_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="3600" :step="1" required @update:model-value="configurationDirty = true" /><small>建议 15 秒，范围 1–3600 秒</small></label>
                <label><span>重试基准间隔（秒）</span><NumberField v-model="configuration.email_retry_base_seconds" name="email_retry_base_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="86400" :step="1" required @update:model-value="configurationDirty = true" /><small>后续重试间隔逐次延长</small></label>
              </div>
            </fieldset>

            <fieldset class="configuration-card smtp-configuration-card">
              <legend>SMTP 邮件服务</legend>
              <label class="setting-switch flex items-center gap-2"><Checkbox v-model="configuration.smtp_enabled" name="smtp_enabled" @update:model-value="configurationDirty = true"  /><span><strong>启用 SMTP 发送</strong><small>关闭时仍可编辑并保存参数</small></span></label>
              <div class="setting-fields smtp-fields">
                <label class="span-two"><span>SMTP 服务器</span><Input class="system-code" v-model.trim="configuration.smtp_host" name="smtp_host" autocomplete="off" spellcheck="false" :required="configuration.smtp_enabled" :maxlength="255" placeholder="例如：mail.example.com" aria-describedby="smtp-host-hint" /><small id="smtp-host-hint">填写服务器域名或 IP，不填 https:// 或网页路径。</small></label>
                <label><span>端口</span><NumberField class="system-code" v-model="configuration.smtp_port" name="smtp_port" inputmode="numeric" autocomplete="off" :min="1" :max="65535" required @update:model-value="configurationDirty = true" /></label>
                <label><span>超时（秒）</span><NumberField v-model="configuration.smtp_timeout_seconds" name="smtp_timeout_seconds" inputmode="numeric" autocomplete="off" :min="1" :max="300" :step="1" required @update:model-value="configurationDirty = true" /></label>
                <label><span>登录账号</span><Input v-model.trim="configuration.smtp_username" name="smtp_username" :maxlength="255" autocomplete="username" spellcheck="false" placeholder="填写邮箱账号，免认证时可留空" /></label>
                <label><span>登录密码</span><ActionInput v-model="configuration.smtp_password" name="smtp_password" type="password" :maxlength="256" autocomplete="new-password" :placeholder="configuration.smtp_password_configured ? '已配置，留空保留原密码' : '邮箱密码或客户端专用密码'" /></label>
                <label><span>发件人邮箱</span><Input v-model.trim="configuration.smtp_from_email" name="smtp_from_email" inputmode="email" spellcheck="false" autocomplete="off" :required="configuration.smtp_enabled" :maxlength="320" placeholder="例如：reports@example.com" type="email" /></label>
                <label><span>发件人名称</span><Input v-model.trim="configuration.smtp_from_name" name="smtp_from_name" autocomplete="off" :maxlength="100" placeholder="例如：切割生产智能产报系统" /></label>
              </div>
              <div class="security-options">
                <span>连接安全</span>
                <label class="flex items-center gap-2"><Checkbox v-model="configuration.smtp_use_tls" name="smtp_use_tls" @update:model-value="selectTls(); configurationDirty = true"  />STARTTLS</label>
                <label class="flex items-center gap-2"><Checkbox v-model="configuration.smtp_use_ssl" name="smtp_use_ssl" @update:model-value="selectSsl(); configurationDirty = true"  />SSL/TLS</label>
                <small>按邮箱管理员提供的方式选择；两项互斥，也可都不选。</small>
              </div>
            </fieldset>
          </div>

        </form>
        <template v-if="configurationLoaded && !configurationLoading" #footer>
          <div class="drawer-footer">
            <FeedbackAlert v-if="configurationError" severity="error" role="alert">{{ configurationError }}</FeedbackAlert>
            <FeedbackAlert v-if="configurationMessage && !configurationDirty" severity="success" role="status">{{ configurationMessage }}</FeedbackAlert>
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
        <form id="automation-schedule-form" class="automation-form" :inert="saving" @submit.prevent="submit" @input.capture="scheduleDirty = true" @change.capture="scheduleDirty = true">
          <fieldset class="schedule-section">
            <legend>报表内容</legend>
            <div class="automation-fields">
              <label class="wide"><span>任务名称</span><Input v-model.trim="form.name" name="schedule_name" autocomplete="off" required :maxlength="80" /></label>
              <label><span>{{ isComprehensive ? '归档设备' : '设备' }}</span><AppSelect v-model="form.device_id" name="schedule_device" required @change="scheduleDirty = true"><option v-for="item in deviceSelection.items.filter(item => !item.type || item.type === 'cutting')" :key="item.id" :value="item.id">{{ item.name }}</option></AppSelect><small v-if="isComprehensive">{{ form.query_window.layout === 'production' ? '综合报表统计已启用的切割设备与小组立焊接线。' : '综合报表统计所有已启用的切割设备。' }}</small><small v-else>计划固定使用此设备。</small></label>
              <label><span>报表类型</span><AppSelect v-model="reportType" name="report_type"><option v-for="(label,key) in reportLabels" :key="key" :value="key">{{ label }}</option></AppSelect></label>
              <label v-if="!isComprehensive"><span>报表期间</span><AppSelect v-model="form.report_period" name="report_period" @change="scheduleDirty = true"><template v-if="form.report_type === 'leadership'"><option value="previous_month">上月</option><option value="current_month">本月</option></template><template v-else><option value="previous_day">前一日</option><option value="current_day">当日</option></template></AppSelect></label>
              <label v-if="!isComprehensive"><span>图表类型</span><AppSelect v-model="form.chart_type" name="chart_type" @change="scheduleDirty = true"><option value="bar_line">柱线组合</option><option value="bar">柱状图</option><option value="line">折线图</option><option value="area">面积图</option></AppSelect></label>
              <template v-if="isComprehensive">
                <label class="wide"><span>报表版式</span><AppSelect v-model="form.query_window.layout" name="query_layout"><option value="standard">原版式</option><option value="production">切割与焊接新版式</option></AppSelect></label>
                <small class="wide">查询区间中的“当日”指计划执行日。</small>
                <label><span>查询开始日</span><AppSelect v-model.number="form.query_window.start_day" name="query_start_day"><option :value="0">当日</option><option :value="-1">前一日</option></AppSelect></label>
                <label><span>查询开始时间</span><Input type="time" v-model="form.query_window.start_time" name="query_start_time" @update:model-value="scheduleDirty = true" /></label>
                <label><span>查询结束日</span><AppSelect v-model.number="form.query_window.end_day" name="query_end_day"><option :value="0">当日</option><option :value="-1">前一日</option></AppSelect></label>
                <label><span>查询结束时间</span><Input type="time" v-model="form.query_window.end_time" name="query_end_time" @update:model-value="scheduleDirty = true" /></label>
              </template>
            </div>
          </fieldset>
          <fieldset class="schedule-section">
            <legend>执行计划</legend>
            <div class="automation-fields">
              <label><span>执行频率</span><AppSelect v-model="form.frequency" name="frequency" @change="scheduleDirty = true"><option value="daily">每日</option><option value="weekly">每周</option><option value="monthly">每月</option></AppSelect></label>
              <label><span>执行时间 <small>（24 小时制{{ form.run_time ? ` · ${form.run_time}` : '' }}）</small></span><Input type="time" v-model="form.run_time" name="run_time" autocomplete="off" required @update:model-value="scheduleDirty = true" /></label>
              <label v-if="form.frequency === 'weekly'"><span>星期</span><AppSelect v-model.number="form.weekday" name="weekday" @change="scheduleDirty = true"><option v-for="(day,index) in ['一','二','三','四','五','六','日']" :key="day" :value="index + 1">星期{{ day }}</option></AppSelect></label>
              <label v-if="form.frequency === 'monthly'"><span>每月执行日</span><NumberField v-model="form.month_day" name="month_day" inputmode="numeric" autocomplete="off" :min="1" :max="28" @update:model-value="scheduleDirty = true" /></label>
              <label><span>最大尝试次数</span><NumberField v-model="form.max_attempts" name="max_attempts" inputmode="numeric" autocomplete="off" :min="1" :max="10" @update:model-value="scheduleDirty = true" /></label>
              <div class="schedule-enabled" :class="{ wide: form.frequency !== 'daily' }">
                <label class="flex items-center gap-2"><Checkbox v-model="form.enabled" name="schedule_enabled" @update:model-value="scheduleDirty = true"  />启用定时任务</label>
              </div>
            </div>
          </fieldset>
          <fieldset class="schedule-section">
            <legend>邮件设置</legend>
            <div class="automation-fields">
              <div class="recipient-field wide" role="group" aria-labelledby="recipient-label">
                <div id="recipient-label" class="recipient-heading">收件人 <span>{{ form.recipients.length }} / 20</span></div>
                <div v-if="form.recipients.length || !recipientInputVisible" class="recipient-tags">
                  <StatusBadge v-for="address in form.recipients" :key="address" closable :disabled="saving" :title="address" @close="removeRecipient(address)"><span class="recipient-address">{{ address }}</span></StatusBadge>
                  <Button size="sm" variant="outline" v-if="!recipientInputVisible" type="button" :disabled="saving || form.recipients.length >= 20" @click="recipientInputVisible = true"><Plus />添加邮箱</Button>
                </div>
                <div v-if="recipientInputVisible" class="recipient-entry">
                  <Input v-model="recipientDraft" autofocus :disabled="saving" :aria-invalid="!!recipientError" placeholder="例如：manager@example.com" name="recipient" inputmode="email" autocomplete="off" :spellcheck="false" aria-label="收件人邮箱" :aria-describedby="recipientError ? 'recipient-error' : undefined" @update:model-value="recipientError = ''" @keydown.enter.prevent="!$event.isComposing && addRecipient()" @keydown.esc.stop.prevent="cancelRecipientInput" />
                  <Button variant="outline" type="button" :disabled="saving" @click="addRecipient">添加</Button>
                  <Button variant="outline" type="button" :disabled="saving" @click="cancelRecipientInput">取消</Button>
                </div>
                <small v-if="recipientInputVisible && !recipientError">可一次添加多个邮箱，用逗号或分号分隔。</small>
                <p v-if="recipientError" id="recipient-error" class="recipient-error" role="alert">{{ recipientError }}</p>
              </div>
              <label class="wide"><span>邮件主题</span><Input v-model.trim="form.subject_template" name="subject_template" autocomplete="off" required /><small>可用：{report_name}、{report_type}、{report_date}</small></label>
              <label class="wide">
                <span>邮件正文</span>
                <Textarea v-model="form.message_body" name="message_body" :maxlength="4000" />
                <small>可选，填写的文字显示在报表前面。</small>
              </label>
              <div class="automation-switches wide">
                <label class="flex items-center gap-2"><Checkbox v-model="form.attach_report" name="attach_report" @update:model-value="scheduleDirty = true"  />附加 HTML 报表</label>
              </div>
            </div>
          </fieldset>
        </form>
        <template #footer>
          <div class="drawer-footer">
            <FeedbackAlert v-if="scheduleError" severity="error" role="alert">{{ scheduleError }}</FeedbackAlert>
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

    <section class="panel automation-list" aria-labelledby="automation-schedules-title">
      <header class="panel-title">
        <div><AppIcon name="tasks" :size="17" class="text-primary" /><h2 id="automation-schedules-title">定时任务</h2><p>{{ status ? `${visibleSchedules.length}${appliedScheduleSearch ? ` / ${schedules.length}` : ''} 个计划` : loading ? '正在读取' : '暂不可用' }}</p></div>
        <form class="automation-search" role="search" aria-label="定时任务检索" @submit.prevent="searchSchedules">
          <ActionInput v-model="scheduleSearch" :maxlength="200" placeholder="检索任务名称" aria-label="任务名称关键词" @clear="clearScheduleSearch" />
          <Button size="sm" :variant="scheduleSearch.trim() === appliedScheduleSearch ? 'outline' : 'default'" type="submit">
            <Search />检索
          </Button>
        </form>
      </header>
      <div v-if="loading && !schedules.length" class="empty" role="status">正在读取定时任务…</div>
      <div v-else-if="!status && error" class="configuration-load-error" role="alert"><span>定时任务暂时无法读取。</span><Button variant="outline" type="button" @click="loadAll">重新读取</Button></div>
      <div v-else class="automation-table-wrap">
        <AutomationScheduleCards :schedules="visibleSchedules" :searching="!!appliedScheduleSearch" :executions="executions"
          :running-schedule-ids="runningScheduleIds" :cancellable-schedule-ids="cancellableScheduleIds" :report-labels="reportLabels" :schedule-labels="scheduleLabels"
          :updating-schedule-ids="updatingScheduleIds" @run="previewId = $event.schedule_id" @cancel="cancelExecution" @edit="openScheduleEditor" @toggle="toggleSchedule" @remove="remove" />
      </div>
    </section>
    <AutomationRunDialog v-if="previewId" :key="previewId" :schedule-id="previewId" :report-labels="reportLabels"
      :running="runningScheduleIds.includes(previewId)" @close="previewId = ''" @confirm="runNow" />

    <section class="panel automation-list" aria-labelledby="automation-deliveries-title">
      <header class="panel-title">
        <div><AppIcon name="send" :size="17" class="text-primary" /><h2 id="automation-deliveries-title">邮件发送记录</h2></div>
        <form class="automation-search" role="search" aria-label="邮件发送记录检索" @submit.prevent="searchDeliveries">
          <ActionInput v-model="deliverySearch" :maxlength="200" placeholder="任务名、邮件主题或收件人" aria-label="邮件记录关键词" @clear="clearDeliverySearch" />
          <Button size="sm" :variant="deliverySearch.trim() === appliedDeliverySearch ? 'outline' : 'default'" type="submit" :loading="deliveryLoading">
            <Search v-if="!deliveryLoading" />检索
          </Button>
        </form>
      </header>
      <div v-if="deliveryLoading && !deliveries.length" class="empty" role="status">正在读取邮件发送记录…</div>
      <div v-else-if="error && !deliveries.length" class="configuration-load-error" role="alert"><span>邮件发送记录暂时无法读取。</span><Button variant="outline" type="button" @click="loadAll">重新读取</Button></div>
      <div v-else class="automation-table-wrap delivery-table-wrap">
        <AutomationDeliveryTable :deliveries="deliveries" :searching="!!appliedDeliverySearch" :delivery-total="deliveryTotal" :delivery-page="deliveryPage" :delivery-loading="deliveryLoading" :paginate="!!status && deliveryTotal > 0" :delivery-labels="deliveryLabels" @page="changeDeliveryPage" @retry="retry" @open="openDelivery" />
      </div>
    </section>
    <EmailDeliveryResolution v-if="selectedDelivery" :key="selectedDelivery.delivery_id" :delivery="selectedDelivery" @dirty="resolutionDirty = $event" @saving="resolutionSaving = $event" @resolved="deliveryResolved" @close="selectedDelivery = null; resolutionDirty = false" />
  </div>
</template>

<style scoped>
.smtp-address { color:var(--text-color-3); font-size:var(--font-auxiliary); overflow-wrap:anywhere; }
.automation-overview > :deep(.home-kpi--report) {
  grid-template-columns:minmax(0,1fr) auto; grid-template-rows:auto; align-items:center;
  gap:var(--space-2); padding:var(--space-4);
}
.automation-table-wrap :deep([data-slot="table-container"]:has(td[colspan])) { border:0; background:color-mix(in srgb,var(--muted) 50%,transparent); }
.automation-table-wrap :deep(td[colspan]) { border:0; background:color-mix(in srgb,var(--muted) 50%,var(--card)); color:var(--muted-foreground); }
.automation-page .panel-title { gap:var(--space-3); padding:var(--space-2) var(--space-4); }
.automation-page .panel-title h2 { font-size:var(--font-section-title); }
.automation-page .panel-title p { margin:0; font-size:var(--font-auxiliary); line-height:1.5; text-align:right; }
.automation-list, .automation-table-wrap { min-width:0; }
.automation-table-wrap { padding:var(--space-4); }
.automation-table-wrap :deep(.app-report-pagination) { padding:var(--space-4) 0 0; }
.automation-search { display:flex; align-items:center; gap:var(--space-2); min-width:0; }
.automation-search :deep([data-slot="input"]) { width:260px; max-width:100%; min-width:0; height:32px; font-size:13px; }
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
.smtp-configuration-card { padding-top:var(--space-3); border-top:var(--border-width) solid var(--theme-divider-color); }
.setting-switch {
  display:flex; align-items:center; gap:var(--space-2); width:100%; margin-bottom:var(--space-3); padding:var(--space-3);
  border:var(--border-width) solid var(--theme-border-color); border-radius:var(--card-radius); background:var(--theme-hover-color);
}
.setting-switch strong, .setting-switch small { display:block; font-size:var(--font-auxiliary); }
.setting-switch small { margin-top:var(--space-1); color:var(--text-color-3); }
.setting-fields, .automation-fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--space-3); }
.setting-fields .span-two, .automation-form .wide { grid-column:1 / -1; }
.setting-fields label, .automation-fields > label { display:grid; align-content:start; min-width:0; gap:var(--space-1); }
.setting-fields label > span, .automation-fields > label > span, .recipient-heading {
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
.recipient-heading { display:flex; justify-content:space-between; margin-bottom:var(--space-2); }
.recipient-heading > span { color:var(--text-color-3); font-weight:400; }
.recipient-tags { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); max-height:160px; overflow-y:auto; padding-block:var(--space-1); }
.recipient-tags :deep([data-slot="badge"]) { max-width:100%; }
.recipient-address { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.recipient-entry { display:flex; flex-wrap:wrap; gap:var(--space-2); margin-top:var(--space-2); }
.recipient-entry :deep([data-slot="input"]) { flex:1 1 200px; min-width:0; }
.recipient-error { margin:var(--space-2) 0 0; color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
.automation-form { gap:var(--space-6); }
.schedule-section { margin:0; padding:0; min-width:0; border:0; }
.schedule-section + .schedule-section legend { width:100%; border-top:1px solid var(--surface-edge); padding-top:var(--space-4); }
.schedule-section legend { margin-bottom:var(--space-3); font-size:var(--font-section-title); font-weight:600; color:var(--text-color-1); }
.schedule-section .automation-fields { column-gap:var(--space-4); }
.schedule-enabled,.automation-switches { display:flex; align-items:center; color:var(--text-color-2); font-size:var(--font-body); }
.schedule-enabled { align-self:end; min-height:var(--control-height-md); }
.configuration-load-error {
  display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:var(--space-3); padding:var(--space-4);
  color:rgb(var(--error-color)); font-size:var(--font-body);
}
.automation-empty, .automation-page .empty { padding:var(--space-6) var(--space-4); color:var(--text-color-3); font-size:var(--font-auxiliary); text-align:center; }
@media (max-width: 760px) {
  .automation-overview { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .automation-search { width:100%; }
  .automation-search :deep([data-slot="input"]) { flex:1; width:auto; }
  .automation-page .panel-title { align-items:flex-start; flex-direction:column; }
  .automation-page .panel-title p { text-align:left; }
}
@media (max-width: 500px) {
  .setting-fields, .automation-fields { grid-template-columns:minmax(0,1fr); }
  .drawer-actions > span { flex-basis:100%; }
}
</style>
