import type { PushBatchItem } from '../utils/cuttingDispatchBatch'
import type { Ref } from 'vue'
import type { CuttingDispatch, CuttingFile, CuttingStatus, DispatchCreationResult } from '../types/cutting'
import { computed, reactive, ref } from 'vue'
import { createCuttingDispatchBatch, executeCuttingDispatch, getCuttingDispatch } from '../api/dispatch'
import { parseCuttingInstructionFilename } from '../utils/cuttingInstructionName'
import { cuttingFileKey as fileKey, matchesDispatchTarget, batchItemError, countBatchStatuses } from '../utils/cuttingDispatchBatch'
import { toError } from '../utils/errors'

export function useCuttingDispatchBatch({ selectedFiles, clearSelectedFiles, dispatchForm, systemStatus, operatingId, loadHistory, refreshVisibleFileStatuses, loadFiles, showNotice }: {
  selectedFiles: Ref<Map<string, CuttingFile>>
  clearSelectedFiles: () => void
  dispatchForm: { machineIp: string }
  systemStatus: Ref<CuttingStatus | null>
  operatingId: Ref<string>
  loadHistory: () => Promise<void>
  refreshVisibleFileStatuses: () => Promise<void>
  loadFiles: (page?: number) => Promise<void>
  showNotice: (message: string, type?: string) => void
}) {
  const bulkQuantity = ref(1)
  const pushBatch = reactive({
    visible: false,
    saving: false,
    resultsReady: false,
    items: [] as PushBatchItem[],
    completed: 0,
    total: 0,
    currentFilename: '',
    error: '',
  })
  const originalMachine = ref('')
  const pushBatchDirty = computed(() => pushBatch.visible && !pushBatch.resultsReady && (
    dispatchForm.machineIp !== originalMachine.value
    || bulkQuantity.value !== 1
    || pushBatch.items.some(item =>
      item.segmentName !== (item.parsed?.intermediateProduct ?? '')
      || item.material !== (item.parsed?.material ?? '')
      || item.thickness !== (item.parsed?.thickness ?? '') || item.quantity !== 1)
  ))
  const invalidBatchCount = computed(() => pushBatch.items.filter((item) => batchItemError(item)).length)
  const batchStatusCounts = computed(() => countBatchStatuses(pushBatch.items))

  function createPushBatchItem(file: CuttingFile): PushBatchItem {
    const filename = file.document_no || file.physical_file_name || ''
    const parsed = parseCuttingInstructionFilename(filename)
    return {
      referenceKey: fileKey(file),
      documentId: String(file.document_id),
      versionId: file.version_id || null,
      filePath: file.normalized_path || '',
      filename,
      version: String(file.version || file.physical_version_code?.trim() || file.physical_version_no || '--'),
      parsed,
      segmentName: parsed?.intermediateProduct || '',
      material: parsed?.material || '',
      thickness: parsed?.thickness ?? '',
      quantity: 1,
      status: 'pending',
      error: '',
      dispatchId: '',
      retryable: false,
    }
  }



  function openPushBatch(files = [...selectedFiles.value.values()]) {
    if (pushBatch.visible || pushBatch.saving || operatingId.value) return
    if (!files.length) {
      showNotice('请先选择要推送的文件。', 'error')
      return
    }
    pushBatch.items = files.map(createPushBatchItem)
    pushBatch.completed = 0
    pushBatch.total = pushBatch.items.length
    pushBatch.currentFilename = ''
    pushBatch.error = ''
    pushBatch.resultsReady = false
    bulkQuantity.value = 1
    originalMachine.value = dispatchForm.machineIp
    pushBatch.visible = true
  }

  function closePushBatch() {
    if (!pushBatch.visible || pushBatch.saving) return
    dispatchForm.machineIp = originalMachine.value
    pushBatch.visible = false
  }

  function removePushBatchItem(item: PushBatchItem) {
    if (pushBatch.saving || pushBatch.resultsReady) return
    pushBatch.items = pushBatch.items.filter((candidate) => candidate.referenceKey !== item.referenceKey)
    pushBatch.total = pushBatch.items.length
    if (!pushBatch.items.length) closePushBatch()
  }

  function applyBulkQuantity() {
    const quantity = Number(bulkQuantity.value)
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > 10000) {
      pushBatch.error = '统一数量必须是 1–10000 的整数。'
      return
    }
    pushBatch.items.forEach((item) => { item.quantity = quantity; item.invalidQuantity = false })
    pushBatch.error = ''
  }

  function batchRequestItem(item: PushBatchItem) {
    return {
      document_id: item.documentId,
      document_no: item.filename,
      version_id: item.versionId,
      file_path: item.filePath,
      segment_name: item.segmentName.trim() || null,
      material: item.material.trim() || null,
      thickness: item.thickness === '' ? null : Number(item.thickness),
      quantity: item.quantity ?? 1,
    }
  }


  function applyCreationResult(item: PushBatchItem, result: DispatchCreationResult | undefined) {
    item.dispatchId = result?.dispatch?.dispatch_id || ''
    item.retryable = false
    if (result?.status === 'created' && item.dispatchId) {
      item.status = 'pending'
      item.error = ''
      return true
    }
    item.status = result?.status === 'duplicate' ? 'duplicate' : 'failed'
    item.error = result?.error || '任务创建结果不完整，请核对派发记录后重试'
    if (item.status === 'duplicate' && result?.dispatch) applyTaskStatus(item, result.dispatch)
    return false
  }


  function markSent(item: PushBatchItem) {
    item.status = 'sent'
    selectedFiles.value.delete(item.referenceKey)
  }

  function applyTaskStatus(item: PushBatchItem, current: CuttingDispatch, executionError = '') {
    const latestError = executionError || current.last_error
    if (!matchesDispatchTarget(current, item, dispatchForm.machineIp)) {
      item.retryable = false
      item.error = '已有任务的文件或机床不一致，请核对派发记录'
      return
    }
    item.segmentName = current.segment_name ?? ''
    item.material = current.material ?? ''
    item.thickness = current.thickness ?? ''
    item.quantity = current.quantity
    item.retryable = current.can_execute
    if (current.status === 'sent') {
      markSent(item)
      item.error = ''
    } else if (!current.can_execute) {
      if (latestError || !item.error) {
        item.error = `${latestError || current.status_label}；${current.stage_label}，请核对派发记录和魔盒状态`
      }
    } else if (item.status === 'duplicate') {
      item.error = '已显示原任务参数，核对后可继续执行'
    } else {
      item.status = 'failed'
      item.error = latestError || item.error || '当前任务可安全重试'
    }
  }

  async function syncBatchItem(item: PushBatchItem, executionError = '') {
    applyTaskStatus(item, await getCuttingDispatch(item.dispatchId), executionError)
  }

  async function executeBatchItem(item: PushBatchItem) {
    item.status = 'pushing'
    item.retryable = false
    item.error = ''
    pushBatch.currentFilename = item.filename
    operatingId.value = item.dispatchId
    try {
      const completed = await executeCuttingDispatch(item.dispatchId)
      markSent(item)
      if (completed.local_file_cleanup?.error) item.error = completed.local_file_cleanup.error
    } catch (caught) {
      const error = toError(caught)
      item.status = 'failed'
      item.error = error.message
      try {
        await syncBatchItem(item, error.message)
      } catch {
        item.error = `${error.message}；任务状态未知，请先核对状态，不要重复上传`
      }
    } finally {
      operatingId.value = ''
    }
  }

  async function refreshBatchHistory() {
    await Promise.allSettled([loadHistory(), refreshVisibleFileStatuses()])
    const counts = batchStatusCounts.value
    const cleanupWarnings = pushBatch.items.filter((item) => item.status === 'sent' && item.error).length
    showNotice(
      `文件派发结果：成功 ${counts.sent} 项，失败 ${counts.failed} 项，重复 ${counts.duplicate} 项${cleanupWarnings ? `，本地文件清理警告 ${cleanupWarnings} 项` : ''}。`,
      counts.failed || counts.duplicate || cleanupWarnings ? 'error' : 'info',
    )
  }

  async function submitPushBatch() {
    if (!pushBatch.visible || pushBatch.saving || pushBatch.resultsReady || operatingId.value) return
    pushBatch.error = ''
    if (!dispatchForm.machineIp) {
      pushBatch.error = '请选择目标机床。'
      return
    }
    if (!pushBatch.items.length) {
      pushBatch.error = '请至少保留一个文件。'
      return
    }
    if (invalidBatchCount.value === pushBatch.items.length) {
      pushBatch.error = `还有 ${invalidBatchCount.value} 个文件的加工参数有误，请先修正。`
      return
    }
    if (!systemStatus.value?.can_push) {
      pushBatch.error = '当前文件来源或推送服务不可用。'
      return
    }

    pushBatch.saving = true
    pushBatch.resultsReady = false
    pushBatch.completed = 0
    pushBatch.total = pushBatch.items.length
    pushBatch.currentFilename = '正在创建独立派发任务'
    const validItems = pushBatch.items.filter((item) => {
      item.error = batchItemError(item)
      item.status = item.error ? 'failed' : 'pending'
      item.dispatchId = ''
      item.retryable = false
      return !item.error
    })

    try {
      const created = await createCuttingDispatchBatch({
        machine_ip: dispatchForm.machineIp,
        items: validItems.map(batchRequestItem),
      })
      const createdItems = []
      for (const [index, item] of validItems.entries()) {
        const result = created.items.at(index)
        if (result && String(result.document_id) !== item.documentId) {
          item.status = 'failed'
          item.error = '任务创建结果与所选文件不一致，请核对派发记录'
          continue
        }
        if (applyCreationResult(item, result)) createdItems.push(item)
      }

      pushBatch.completed = pushBatch.items.length - createdItems.length
      for (const item of createdItems) {
        await executeBatchItem(item)
        pushBatch.completed += 1
      }

      pushBatch.resultsReady = true
      pushBatch.currentFilename = ''
      await refreshBatchHistory()
    } catch (caught) {
      const error = toError(caught)
      pushBatch.error = `任务创建结果未确认：${error.message}。重新提交时已创建的活动任务会显示为重复，请先核对其状态。`
    } finally {
      pushBatch.saving = false
      operatingId.value = ''
    }
  }

  async function retryBatchItem(item: PushBatchItem) {
    if (pushBatch.saving || batchItemError(item) || !['failed', 'duplicate'].includes(item.status)) return
    pushBatch.saving = true
    pushBatch.error = ''
    pushBatch.completed = 0
    pushBatch.total = 1
    pushBatch.currentFilename = item.filename
    try {
      if (item.dispatchId) {
        await syncBatchItem(item)
        if (!item.retryable) return
      } else {
        const created = await createCuttingDispatchBatch({
          machine_ip: dispatchForm.machineIp,
          items: [batchRequestItem(item)],
        })
        if (!applyCreationResult(item, created.items.at(0))) return
      }
      await executeBatchItem(item)
    } catch (caught) {
      const error = toError(caught)
      item.status = 'failed'
      item.retryable = false
      item.error = `${error.message}；请核对任务状态后再重试`
    } finally {
      pushBatch.completed = 1
      pushBatch.currentFilename = ''
      pushBatch.saving = false
      await refreshBatchHistory()
    }
  }

  async function checkBatchItem(item: PushBatchItem) {
    if (pushBatch.saving || !item.dispatchId) return
    pushBatch.saving = true
    try {
      await syncBatchItem(item)
    } catch (caught) {
      const error = toError(caught)
      item.retryable = false
      item.error = `任务状态核对失败：${error.message}`
    } finally {
      pushBatch.saving = false
      await Promise.allSettled([loadHistory(), refreshVisibleFileStatuses()])
    }
  }

  async function retryHistoryItem(task: CuttingDispatch) {
    if (!task.can_execute || operatingId.value || pushBatch.visible || pushBatch.saving) return
    operatingId.value = task.dispatch_id
    try {
      const completed = await executeCuttingDispatch(task.dispatch_id)
      const key = fileKey({ ...task, normalized_path: task.relative_path })
      if (selectedFiles.value.get(key)?.document_no === task.document_no) selectedFiles.value.delete(key)
      showNotice(completed.local_file_cleanup?.error || `已派发 ${task.document_no} 至 ${task.machine_ip}`)
    } catch (caught) {
      showNotice(toError(caught).message, 'error')
    } finally {
      await Promise.allSettled([loadHistory(), refreshVisibleFileStatuses()])
      operatingId.value = ''
    }
  }

  async function refreshBatchCatalog() {
    if (pushBatch.saving) return
    closePushBatch()
    clearSelectedFiles()
    await loadFiles(1)
  }

  return { bulkQuantity, pushBatch, pushBatchDirty, invalidBatchCount, batchStatusCounts, batchItemError, openPushBatch, closePushBatch, removePushBatchItem, applyBulkQuantity, submitPushBatch, retryBatchItem, retryHistoryItem, checkBatchItem, refreshBatchCatalog }
}

export type PushBatchState = ReturnType<typeof useCuttingDispatchBatch>['pushBatch']
