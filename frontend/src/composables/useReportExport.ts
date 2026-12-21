import { toError } from '../utils/errors'
import { throwIfAborted } from '../utils/abort.ts'
import type { ExportFormat } from '../types/api'
import type { ReportCreateRequest } from '../types/reports'
import { computed, onBeforeUnmount, onDeactivated, ref, shallowRef } from 'vue'
import { createReport, createReportKey, downloadReport, ReportGenerationError, waitForReport } from '../api/reportExport.ts'
import { getDeviceId } from '../state/deviceContext.ts'

type ExportRequest = { payload: ReportCreateRequest; format: ExportFormat; deviceId: string; idempotencyKey: string;
  reportId?: string; htmlReady?: boolean }

export function useReportExport() {
  const controller = shallowRef<AbortController>()
  const exporting = computed(() => !!controller.value)
  const error = ref('')
  const retryLabel = ref('确认创建结果')
  let lastRequest: ExportRequest | null = null

  function exportReport(payload: ReportCreateRequest, format: ExportFormat = 'html') {
    if (exporting.value) return
    const deviceId = getDeviceId()
    if (lastRequest && !lastRequest.reportId && lastRequest.deviceId === deviceId &&
        JSON.stringify(lastRequest.payload) === JSON.stringify(payload)) {
      lastRequest.format = format
    } else {
      lastRequest = { payload, format, deviceId, idempotencyKey: createReportKey() }
    }
    return deliver(lastRequest)
  }

  async function deliver(request: ExportRequest) {
    controller.value = new AbortController()
    const signal = controller.value.signal
    error.value = ''
    try {
      if (!request.reportId) {
        const job = await createReport(request.payload, request)
        request.reportId = job.report_id
      }
      throwIfAborted(signal)
      if (!request.htmlReady) {
        await waitForReport(request.reportId, { signal, deviceId: request.deviceId })
        request.htmlReady = true
      }
      await downloadReport(request.reportId, request.format, { signal, deviceId: request.deviceId })
      lastRequest = null
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError') {
        if (exception instanceof ReportGenerationError || (exception.status === 404 && request.reportId)) {
          lastRequest = { ...request, reportId: undefined, htmlReady: false, idempotencyKey: createReportKey() }
          retryLabel.value = '重新生成'
        } else {
          retryLabel.value = request.htmlReady ? `重试下载 ${request.format.toUpperCase()}` : request.reportId ? '继续下载' : '确认创建结果'
        }
        error.value = exception.message
      }
    } finally {
      controller.value = undefined
    }
  }

  function retryExport() {
    if (!lastRequest || exporting.value) return
    return deliver(lastRequest)
  }

  const pause = () => controller.value?.abort()
  onDeactivated(pause)
  onBeforeUnmount(pause)
  return { exporting, error, retryLabel, exportReport, retryExport }
}
