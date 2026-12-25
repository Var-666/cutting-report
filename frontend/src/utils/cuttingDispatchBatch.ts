import type { parseCuttingInstructionFilename } from './cuttingInstructionName'
import type { CuttingDispatch, CuttingFile } from '../types/cutting'

export function cuttingFileKey(file: Pick<CuttingFile, 'document_id' | 'version_id' | 'normalized_path'>) {
  return JSON.stringify([file.document_id, file.version_id, file.normalized_path])
}

export function matchesDispatchTarget(current: CuttingDispatch, item: PushBatchItem, machineIp: string) {
  return current.document_id === item.documentId
    && current.document_no === item.filename
    && current.version_id === item.versionId
    && current.relative_path === item.filePath
    && current.machine_ip === machineIp
}

export interface PushBatchItem { referenceKey: string; documentId: string; versionId: string | null; filePath: string; filename: string; version: string; parsed: ReturnType<typeof parseCuttingInstructionFilename>; segmentName: string; material: string; thickness: number | string; quantity: number | null; invalidThickness?: boolean; invalidQuantity?: boolean; status: 'pending' | 'pushing' | 'sent' | 'duplicate' | 'failed'; error: string; dispatchId: string; retryable: boolean }

export function batchItemError(item: PushBatchItem) {
  const segment = String(item.segmentName || '').trim()
  if (segment.length > 80 || /[\u0000-\u001f\u007f]/.test(segment)) return '分段名不能超过80字或包含控制字符'
  if (item.invalidThickness) return '板厚输入格式不正确'
  if (item.invalidQuantity) return '加工数量输入格式不正确'
  const thickness = Number(item.thickness)
  if (item.thickness !== '' && (!Number.isFinite(thickness) || thickness <= 0 || thickness > 1000)) return '板厚必须大于 0 且不超过 1000 mm'
  const quantity = item.quantity ?? 1
  if (!Number.isInteger(quantity) || quantity < 1 || quantity > 10000) return '加工数量必须是 1–10000 的整数'
  return ''
}

export function countBatchStatuses(items: PushBatchItem[]) {
  const counts = { sent: 0, duplicate: 0, failed: 0, pending: 0 }
  for (const { status } of items) counts[status === 'pushing' ? 'pending' : status] += 1
  return counts
}

export function batchStatusLabel(item: PushBatchItem) {
  return {
    pending: '待创建',
    pushing: '下载并推送中',
    sent: '已推送',
    duplicate: '已有未完成任务',
    failed: '失败',
  }[item.status] || '待创建'
}
