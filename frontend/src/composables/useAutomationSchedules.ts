import { useMutation, useQueries } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import type { ManualRunPreview, ScheduledRun } from '../api/generated/types.gen'
import type { Ref } from 'vue'
import type { ConfirmOptions } from './useConfirm'
import type { AutomationExecution, AutomationSchedule, SchedulePayload } from '../types/automation'
import { computed, onActivated, onBeforeUnmount, onUnmounted, onDeactivated, reactive, ref, watch } from 'vue'
import { cancelAutomationRun, deleteAutomationSchedule, getAutomationRun, runAutomationSchedule, saveAutomationSchedule } from '../api/automation'
import { deviceSelection } from '../state/devices'
import { toError } from '../utils/errors'

export function useAutomationSchedules({ hasUnsavedChanges, message, error, refresh, confirm }: {
  hasUnsavedChanges: Ref<boolean>
  message: Ref<string>
  error: Ref<string>
  refresh: () => Promise<void>
  confirm: (options: ConfirmOptions) => Promise<boolean>
}) {
  const editingId = ref('')
  const scheduleError = ref('')
  const executions = reactive<Partial<Record<string, AutomationExecution>>>({})
  const activeExecutions = () => Object.values(executions).filter(item => item !== undefined)
  const runningScheduleIds = computed(() => activeExecutions().filter(isRunning).map(item => item.schedule_id))
  const cancellableScheduleIds = computed(() => activeExecutions().filter(canCancel).map(item => item.schedule_id))
  const removing = new Set<string>()
  const active = ref(true)
  let disposed = false
  const isDisposed = () => disposed

  function isRunning(execution: AutomationExecution) {
    return !['sent', 'failed', 'unknown', 'cancelled', 'submission_failed'].includes(execution.status)
  }

  function canCancel(execution: AutomationExecution) {
    return !!execution.run_id && ['queued', 'generating', 'analysis_wait', 'email_pending', 'retry_wait'].includes(execution.status)
  }

  const progress = computed(() => active.value ? activeExecutions().flatMap(execution => {
    const runId = execution.run_id
    if (!runId || execution.cancelling || !isRunning(execution)) return []
    return [{
      queryKey: ['automation-run', runId],
      initialData: { runId, run: null }, staleTime: Infinity, refetchInterval: 2000, refetchIntervalInBackground: true,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<{ runId: string; run: ScheduledRun | null }> => ({ runId, run: await getAutomationRun(runId, { signal }) }),
    }]
  }) : [])
  const runs = useQueries({ queries: progress }, queryClient)
  function releaseFinishedRuns() {
    queryClient.removeQueries({ queryKey: ['automation-run'], type: 'inactive' })
  }
  watch(progress, releaseFinishedRuns, { flush: 'post' })
  onUnmounted(releaseFinishedRuns)
  watch(runs, results => {
    if (!active.value || disposed) return
    let changed = false
    for (const result of results) {
      const { runId, run } = result.data
      const execution = activeExecutions().find(item => item.run_id === runId)
      if (!execution || execution.cancelling || !isRunning(execution)) continue
      if (result.error) execution.monitoring_error = `进度暂时读取失败：${result.error.message}。正在重新读取，请勿重复执行。`
      else if (run) {
        changed ||= execution.status !== run.status
        Object.assign(execution, { status: run.status, last_error: run.last_error, monitoring_error: '' })
      }
    }
    if (changed) return refresh()
  })
  onDeactivated(() => { active.value = false })
  onActivated(() => { active.value = true })
  onBeforeUnmount(() => { disposed = true })
  const recipientInputVisible = ref(false)
  const recipientDraft = ref('')
  const recipientError = ref('')
  const emptyQueryWindow = (): NonNullable<SchedulePayload['query_window']> => ({
    start_day: 0, start_time: '07:00', end_day: 0, end_time: '17:00', layout: 'standard',
  })
  const emptyForm = (): Omit<Required<SchedulePayload>, 'weekday' | 'query_window'> & {
    weekday: number
    query_window: NonNullable<SchedulePayload['query_window']>
  } => ({
    device_id: deviceSelection.items.find(line => line.type === 'cutting')?.id || '',
    name: '每日车间报表',
    report_type: 'workshop',
    frequency: 'daily',
    run_time: '18:00',
    weekday: 1,
    month_day: 1,
    report_period: 'previous_day',
    query_window: emptyQueryWindow(),
    message_body: '',
    recipients: [],
    subject_template: '{report_name} - {report_date}',
    chart_type: 'bar_line',
    attach_report: true,
    max_attempts: 3,
    enabled: true,
  })
  const form = reactive(emptyForm())

  function cancelRecipientInput() {
    recipientInputVisible.value = false
    recipientDraft.value = ''
    recipientError.value = ''
  }

  function addRecipient() {
    const addresses = recipientDraft.value.split(/[\n,;，；]+/).map(item => item.trim().toLowerCase())
      .filter(Boolean).map(item => item.replace(/^<([^<>]+)>$/, '$1'))
    if (!addresses.length || addresses.some(address => {
      if (address.length > 320 || !/^[a-z0-9!#$%&'*+/=?^_`{|}~.-]+@[a-z0-9.-]+$/.test(address)) return true
      const [local, domain] = address.split('@')
      return local.startsWith('.') || local.endsWith('.') || local.includes('..')
        || domain.split('.').some(label => !label || label.startsWith('-') || label.endsWith('-'))
    })) {
      recipientError.value = '请输入有效的邮箱地址'
      return false
    }
    const recipients = [...new Set([...form.recipients, ...addresses])]
    if (recipients.length > 20) {
      recipientError.value = '最多添加 20 个收件人'
      return false
    }
    form.recipients = recipients
    hasUnsavedChanges.value = true
    cancelRecipientInput()
    return true
  }

  function removeRecipient(address: string) {
    form.recipients = form.recipients.filter(item => item !== address)
    hasUnsavedChanges.value = true
    recipientError.value = ''
  }

  const reportType = computed<SchedulePayload['report_type'] | 'comprehensive'>({
    get: () => form.report_period === 'custom_time' ? 'comprehensive' : form.report_type,
    set: (value) => {
      if (value === 'comprehensive') {
        form.report_type = 'workshop'
        form.report_period = 'custom_time'
      } else {
        form.report_type = value
        const periods: NonNullable<SchedulePayload['report_period']>[] = value === 'leadership'
          ? ['previous_month', 'current_month'] : ['previous_day', 'current_day']
        if (!periods.includes(form.report_period)) form.report_period = periods[0]
      }
      hasUnsavedChanges.value = true
    },
  })

  function resetForm() {
    cancelRecipientInput()
    scheduleError.value = ''
    editingId.value = ''
    Object.assign(form, emptyForm())
    hasUnsavedChanges.value = false
  }

  function editSchedule(item: AutomationSchedule) {
    cancelRecipientInput()
    scheduleError.value = ''
    hasUnsavedChanges.value = false
    editingId.value = item.schedule_id
    Object.assign(form, {
      device_id: item.device_id,
      name: item.name,
      report_type: item.report_type,
      frequency: item.frequency,
      run_time: item.run_time,
      weekday: item.weekday || 1,
      month_day: item.month_day || 1,
      report_period: item.report_period,
      query_window: { ...emptyQueryWindow(), ...item.query_window },
      message_body: item.message_body ?? '',
      recipients: [...item.recipients],
      subject_template: item.subject_template,
      chart_type: item.chart_type,
      attach_report: item.attach_report,
      max_attempts: item.max_attempts,
      enabled: item.enabled,
    })
  }

  function payload() {
    return {
      device_id: form.device_id,
      name: form.name,
      report_type: form.report_type,
      frequency: form.frequency,
      run_time: form.run_time,
      weekday: form.frequency === 'weekly' ? Number(form.weekday) : null,
      month_day: form.frequency === 'monthly' ? Number(form.month_day) : null,
      report_period: form.report_period,
      ...(form.report_period === 'custom_time' ? { query_window: { ...form.query_window } } : {}),
      ...(form.message_body ? { message_body: form.message_body } : {}),
      recipients: [...form.recipients],
      subject_template: form.subject_template,
      chart_type: form.chart_type,
      attach_report: form.attach_report,
      max_attempts: Number(form.max_attempts),
      enabled: form.enabled,
    }
  }

  const { mutateAsync: save, isPending: saving } = useMutation({
    mutationKey: ['automation', 'save-schedule'],
    mutationFn: ({ body, id }: { body: SchedulePayload; id: string }) => saveAutomationSchedule(body, id),
    onSuccess: async () => {
      if (isDisposed()) return
      message.value = editingId.value ? '定时任务已更新' : '定时任务已创建'
      resetForm()
      await refresh()
    },
  }, queryClient)

  async function submit() {
    if (saving.value) return false
    scheduleError.value = ''
    if (recipientDraft.value.trim() && !addRecipient()) return
    if (!form.recipients.length) {
      recipientInputVisible.value = true
      recipientError.value = '至少添加一个收件人'
      return
    }
    error.value = ''
    message.value = ''
    try {
      await save({ body: payload(), id: editingId.value })
      return !isDisposed()
    } catch (caught) {
      if (!isDisposed()) scheduleError.value = toError(caught).message
      return false
    }
  }

  async function runNow(item: ManualRunPreview) {
    if (isDisposed() || runningScheduleIds.value.includes(item.schedule_id)) return
    const execution = reactive<AutomationExecution>({
      schedule_id: item.schedule_id, schedule_name: item.name, status: 'submitting',
    })
    executions[item.schedule_id] = execution
    error.value = ''
    message.value = ''
    try {
      const run = await runAutomationSchedule(item.schedule_id, { revision: item.revision })
      if (isDisposed()) return
      Object.assign(execution, { run_id: run.run_id, status: run.status, last_error: run.last_error })
      message.value = `已提交“${item.name}”，报表生成后将自动发送。`
      await refresh()
    } catch (caught) {
      if (!isDisposed()) {
        const failure = toError(caught)
        if (failure.status === 409) {
          delete executions[item.schedule_id]
          error.value = failure.message
          return
        }
        execution.status = 'submission_failed'
        execution.last_error = `提交未确认：${failure.message}。请先查看发送记录，避免重复执行。`
      }
    }
  }

  function restoreExecutions(items: AutomationSchedule[]) {
    for (const item of items) {
      const id = item.active_manual_run_id
      const status = item.active_manual_run_status
      const current = executions[item.schedule_id]
      if (!id || !status || (current && (current.run_id === id || isRunning(current)))) continue
      const execution = reactive<AutomationExecution>({ run_id: id, schedule_id: item.schedule_id, schedule_name: item.name, status })
      executions[item.schedule_id] = execution
    }
  }

  async function cancelExecution(execution: AutomationExecution) {
    const runId = execution.run_id
    if (!runId || !canCancel(execution) || execution.cancelling || isDisposed()) return
    execution.cancelling = true
    error.value = ''
    message.value = ''
    try {
      const result = await cancelAutomationRun(runId)
      if (isDisposed()) return
      Object.assign(execution, { status: result.status, last_error: result.last_error, monitoring_error: '' })
      message.value = `已取消“${execution.schedule_name}”的本次发送。`
      await refresh()
    } catch (caught) {
      if (!isDisposed()) error.value = toError(caught).message
    } finally {
      execution.cancelling = false
    }
  }

  async function remove(item: AutomationSchedule) {
    const id = item.schedule_id
    const isSaving = () => saving.value
    if (isSaving() || isDisposed() || removing.has(id)) return
    removing.add(id)
    try {
      if (!await confirm({
        title: '删除定时任务？', content: `“${item.name}”将不再按计划运行。历史发送记录会保留。`,
        positiveText: '删除定时任务', type: 'error',
      }) || isSaving() || isDisposed()) return
      await deleteAutomationSchedule(id)
      if (isDisposed()) return
      if (editingId.value === id) resetForm()
      message.value = '定时任务已删除'
      await refresh()
    } catch (caught) {
      if (!isDisposed()) error.value = toError(caught).message
    } finally {
      removing.delete(id)
    }
  }

  watch(() => deviceSelection.items, () => { if (!form.device_id) form.device_id = emptyForm().device_id })

  return { saving, editingId, form, executions, runningScheduleIds, cancellableScheduleIds, reportType, resetForm, editSchedule, submit, runNow, remove, scheduleError,
    restoreExecutions, cancelExecution,
    recipientInputVisible, recipientDraft, recipientError, addRecipient, removeRecipient, cancelRecipientInput }
}
