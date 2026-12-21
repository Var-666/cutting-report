import type { ExportFormat, ReadOptions } from '../types/api'
import { request } from './client.ts'
import { createReport, getReportStatus } from './cutting.ts'
import { throwIfAborted } from '../utils/abort.ts'
import { toError } from '../utils/errors.ts'
import { waitForReportPoll } from './reportRequests.ts'

export { randomRequestId as createReportKey } from './requestCancellation'

type DownloadOptions = ReadOptions & { deviceId?: string }

export async function downloadReport(reportId: string, format: ExportFormat, { signal, deviceId }: DownloadOptions = {}) {
  throwIfAborted(signal)
  const { blob, headers } = await request(`/api/v1/reports/${encodeURIComponent(reportId)}/download?format=${format}`, {
    signal, responseType: 'blob', headers: deviceId ? { 'X-Production-Line': deviceId } : undefined,
  })
  const disposition = headers.get('content-disposition') || ''
  const mediaType = headers.get('content-type')?.split(';')[0].trim().toLowerCase()
  const valid = format === 'pdf' ? mediaType === 'application/pdf'
    : mediaType === 'text/html' && /^attachment(?:;|$)/i.test(disposition)
  if (!valid) throw new Error(`服务器未返回 ${format.toUpperCase()} 文件，请重试`)
  throwIfAborted(signal)
  if (!blob.size) throw new Error(`${format.toUpperCase()} 文件为空，请重试`)
  const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  const plainName = disposition.match(/filename="([^"]+)"/i)?.[1]
  let filename = plainName || `${reportId}.${format}`
  if (encodedName) {
    try {
      filename = decodeURIComponent(encodedName)
    } catch (error) {
      // A malformed filename must not discard a valid download.
      if (!(error instanceof URIError)) throw toError(error)
    }
  }
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export class ReportGenerationError extends Error {}

export async function waitForReport(reportId: string, { signal, deviceId, timeoutMs = 300_000 }: ReadOptions & { deviceId?: string; timeoutMs?: number } = {}) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    throwIfAborted(signal)
    let job
    try {
      job = await getReportStatus(reportId, { signal, deviceId })
    } catch (caught) {
      throwIfAborted(signal)
      const error = toError(caught)
      const status = error.status
      if (status && status < 500 && status !== 408 && status !== 429) throw error
      await waitForReportPoll(signal)
      continue
    }
    throwIfAborted(signal)
    if (job.status === 'completed') return job
    if (job.status === 'failed') throw new ReportGenerationError(job.error?.message || '报告生成失败')
    await waitForReportPoll(signal)
  }
  throw new Error('等待超时，请稍后继续下载。')
}

export { createReport }
