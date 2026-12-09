import { computed, ref, type Ref } from 'vue'
import { downloadWelding, weldingQuery } from '../api/welding'
import type { ExportFormat } from '../types/api'
import type { WeldingQuery } from '../types/welding'
import { toError } from '../utils/errors'
import { useReportExport } from './useReportExport'

export function useWeldingReportExport(activeQuery: Readonly<Ref<WeldingQuery | undefined>>, actionError: Ref<string>) {
  const queued = useReportExport('welding-report-history')
  const exportingCsv = ref(false)
  const exporting = computed(() => queued.exporting.value || exportingCsv.value)
  let exportController: AbortController | undefined

  async function exportReport(format: ExportFormat | 'csv') {
    const values = activeQuery.value
    if (!values || exporting.value) return
    if (format !== 'csv') {
      const { project_no, device_no, anomalies_only, sort_by, descending, start, end } = values
      return queued.exportReport({
        report_type: 'welding', report_date: start, period_start: start, period_end: end,
        parameters: weldingQuery({ project_no, device_no, anomalies_only, sort_by, descending }),
      }, format)
    }
    exportController = new AbortController()
    exportingCsv.value = true
    actionError.value = ''
    try {
      const { page: _page, page_size: _pageSize, ...filters } = values
      const query = new URLSearchParams(Object.entries({
        ...weldingQuery(filters), report_type: 'production', format,
      }).map(([key, value]) => [key, String(value)]))
      await downloadWelding(`/api/v1/welding/export?${query}`, `小组立焊接线-生产统计报表-${values.start}-${values.end}.${format}`, exportController.signal)
    } catch (caught) {
      const exception = toError(caught)
      if (exception.name !== 'AbortError') actionError.value = exception.message
    } finally {
      exportingCsv.value = false
    }
  }

  function cancelExport() {
    exportController?.abort()
  }

  return {
    exporting, exportError: queued.error, exportProgress: queued.progress,
    retryLabel: queued.retryLabel, retryExport: queued.retryExport, exportReport, cancelExport,
  }
}
