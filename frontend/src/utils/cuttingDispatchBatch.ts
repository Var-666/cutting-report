import type { parseCuttingInstructionFilename } from './cuttingInstructionName'
import type { CuttingFile } from '../types/cutting'

export function cuttingFileKey(file: CuttingFile) {
  return JSON.stringify([file.document_id, file.version_id, file.normalized_path])
}

export function matchesDispatchParameters(current: { remote_task_id?: string | null; segment_name?: string | null; document_id?: string; version_id?: string | null; relative_path?: string; machine_ip?: string; material?: string | null; thickness?: number | string | null; quantity?: number | string } | null | undefined, item: { segmentName: string; documentId: string; versionId?: string | null; filePath?: string; material?: string; thickness?: number | string; quantity?: number | string | null } | null | undefined, machineIp: string) {
  if (!current || !item) return false
  const normalizePath = (value: unknown) => String(value || '').replaceAll('\\', '/')
  return String(current.document_id) === item.documentId
    && String(current.version_id || '') === String(item.versionId || '')
    && normalizePath(current.relative_path) === normalizePath(item.filePath)
    && current.machine_ip === machineIp
    && ((!current.remote_task_id && !current.segment_name) || (current.segment_name ?? '') === item.segmentName.trim())
    && String(current.material || '').trim().toLowerCase() === String(item.material || '').trim().toLowerCase()
    && (current.thickness == null ? item.thickness === '' : item.thickness !== '' && Number(current.thickness) === Number(item.thickness))
    && Number(current.quantity) === Number(item.quantity ?? 1)
}

export interface PushBatchItem { referenceKey: string; documentId: string; versionId: string | null; filePath: string; filename: string; version: string; parsed: ReturnType<typeof parseCuttingInstructionFilename>; segmentName: string; material: string; thickness: number | string; quantity: number | null; invalidThickness?: boolean; invalidQuantity?: boolean; status: 'pending' | 'pushing' | 'sent' | 'duplicate' | 'failed'; error: string; dispatchId: string; retryable: boolean; statusChecked: boolean }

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

export function batchStatusLabel(item: PushBatchItem) {
  return {
    pending: '待创建',
    pushing: '下载并推送中',
    sent: '已推送',
    duplicate: '已有未完成任务',
    failed: '失败',
  }[item.status] || '待创建'
}

export function isStaleFileError(item: PushBatchItem) {
  return /版本已变化|路径已变化|PDM中未找到|文件的来源已变化|刷新文件清单后重新选择/.test(item.error)
}
