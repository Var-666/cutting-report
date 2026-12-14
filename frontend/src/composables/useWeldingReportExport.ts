import type { Ref } from 'vue'
import { weldingQuery } from '../api/welding'
import type { ExportFormat } from '../types/api'
import type { WeldingQuery } from '../types/welding'
import { useReportExport } from './useReportExport'

export function useWeldingReportExport(activeQuery: Readonly<Ref<WeldingQuery | undefined>>) {
  const queued = useReportExport('welding-report-history')

  function exportReport(format: ExportFormat) {
    const values = activeQuery.value
    if (!values) return
    const { project_no, device_no, anomalies_only, sort_by, descending, start, end } = values
    return queued.exportReport({
      report_type: 'welding', report_date: start, period_start: start, period_end: end,
      parameters: weldingQuery({ project_no, device_no, anomalies_only, sort_by, descending }),
    }, format)
  }

  return {
    exporting: queued.exporting, exportError: queued.error, exportProgress: queued.progress,
    retryLabel: queued.retryLabel, retryExport: queued.retryExport, exportReport,
  }
}
