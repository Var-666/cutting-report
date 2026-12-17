// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import { browserDownload, createReport, dates, downloadReportPdf, getReportStatus, listReports,
  open } from './welding-workflow-fixtures'

test('welding offers only HTML and PDF and exports both through the report archive', async () => {
  createReport.mockResolvedValue({ report_id: 'welding-job', status: 'pending' })
  listReports.mockResolvedValue({ items: [], page: 1, total: 0 })
  getReportStatus.mockResolvedValue({ report_id: 'welding-job', report_type: 'welding', status: 'completed' })
  const page = await open({ ...dates, project_no: 'P01', device_no: '0' })
  expect(page.wrapper.getComponent(ReportExportMenu).findAll('option:not([disabled])').map(option => option.attributes('value')))
    .toEqual(['html', 'pdf'])
  getReportStatus.mockReturnValueOnce({ report_id: 'welding-job', report_type: 'welding', status: 'completed' })
  await page.export('pdf')
  expect(getReportStatus).toHaveBeenCalledWith('welding-job', 'weld-a')
  expect(downloadReportPdf).toHaveBeenCalledWith('welding-job', 'weld-a')
  expect(browserDownload).toHaveBeenCalledWith('welding-job.pdf')
  await page.export('html')
  expect(createReport).toHaveBeenLastCalledWith({
    report_type: 'welding', report_date: dates.start, period_start: dates.start, period_end: dates.end,
    parameters: { project_no: 'P01', device_no: 0, anomalies_only: false, sort_by: 'time', descending: true },
  }, 'weld-a')
  await vi.waitFor(() => expect(page.router.currentRoute.value.name).toBe('welding-report-history'))
  await flushPromises()
  expect(page.router.currentRoute.value.query.job).toBe('welding-job')
  expect(listReports).toHaveBeenLastCalledWith('1')
})
