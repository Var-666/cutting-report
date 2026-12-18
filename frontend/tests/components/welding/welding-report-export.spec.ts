// @vitest-environment jsdom

import { expect, test, vi } from 'vitest'
import ReportExportMenu from '@/components/reports/ReportExportMenu.vue'
import { browserDownload, createReport, dates, downloadReportPdf, getReportStatus,
  open } from './welding-workflow-fixtures'

test('welding offers only HTML and PDF and exports both without leaving the report', async () => {
  createReport.mockResolvedValue({ report_id: 'welding-job', status: 'pending' })
  getReportStatus.mockReturnValue({ report_id: 'welding-job', report_type: 'welding', status: 'completed' })
  const page = await open({ ...dates, project_no: 'P01', device_no: '0' })
  expect(page.wrapper.getComponent(ReportExportMenu).findAll('option:not([disabled])').map(option => option.attributes('value')))
    .toEqual(['html', 'pdf'])
  await page.export('pdf')
  expect(getReportStatus).toHaveBeenCalledWith('welding-job', 'weld-a')
  expect(downloadReportPdf).toHaveBeenCalledWith('welding-job', 'weld-a')
  expect(browserDownload).toHaveBeenCalledWith('welding-job.pdf')
  await page.export('html')
  expect(createReport).toHaveBeenLastCalledWith({
    report_type: 'welding', report_date: dates.start, period_start: dates.start, period_end: dates.end,
    parameters: { project_no: 'P01', device_no: 0, anomalies_only: false, sort_by: 'time', descending: true },
  }, 'weld-a')
  await vi.waitFor(() => expect(browserDownload).toHaveBeenLastCalledWith('welding-job.html'))
  expect(page.router.currentRoute.value.name).toBe('welding-report')
  expect(page.router.currentRoute.value.query.device_no).toBe('0')
  expect(page.wrapper.find('.welding-results a').exists()).toBe(false)
})
