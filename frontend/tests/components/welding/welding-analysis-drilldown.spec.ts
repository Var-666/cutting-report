// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { deferred } from '../../fixtures/type-fixtures'
import { analyzeWelding, data, dates, getLatestWeldingAnalysis, getWeldingWorkpieceJobs, getWeldingWorkpieces,
  job, open, weldingAnalysis } from './welding-workflow-fixtures'

test('pagination works in both directions while welding analysis is generating', async () => {
  const analysisResult = deferred<unknown>()
  analyzeWelding.mockImplementationOnce(() => analysisResult.promise)
  getWeldingWorkpieces.mockImplementation(async (_kind, query) => data(query, `作业第 ${query.page} 页`, { data_version: '同一分析范围' }))
  const page = await open()
  await page.click('生成分析')
  const signal = analyzeWelding.mock.lastCall?.[3]
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 2 页')
  await page.wrapper.get('button[aria-label="上一页"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.get('.welding-results tbody').text()).toContain('作业第 1 页')
  expect(signal?.aborted).toBe(false)
  analysisResult.resolve(weldingAnalysis('翻页后仍显示分析结果'))
  await flushPromises()
  expect(page.wrapper.get('.analysis-panel').text()).toContain('翻页后仍显示分析结果')
})

test('welding analysis restores its saved result and uses applied filters and version on generation and retry', async () => {
  getLatestWeldingAnalysis.mockResolvedValueOnce(weldingAnalysis('先前焊接分析'))
  const page = await open({ ...dates, project_no: 'P01', device_no: '0' })
  const panel = page.wrapper.get('.analysis-panel')
  expect(panel.text()).toContain('先前焊接分析')
  expect(getLatestWeldingAnalysis).toHaveBeenCalledWith('jobs', expect.objectContaining({ project_no: 'P01', device_no: 0 }), '当前明细', expect.any(AbortSignal), 'weld-a')
  expect(analyzeWelding).not.toHaveBeenCalled()
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.wrapper.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(getLatestWeldingAnalysis).toHaveBeenCalledOnce()
  analyzeWelding.mockRejectedValueOnce(new Error('智能分析模型尚未启用'))
  await page.click('重新分析')
  expect(analyzeWelding).toHaveBeenCalledWith('jobs', expect.objectContaining({ ...dates, project_no: 'P01', device_no: 0, page: 2 }), '当前明细', expect.any(AbortSignal), 'weld-a', true)
  expect(panel.get('[role="alert"]').text()).toContain('智能分析模型尚未启用')
  expect(panel.text()).toContain('先前焊接分析')
  analyzeWelding.mockResolvedValueOnce(weldingAnalysis('已更新焊接分析'))
  await page.click('重试')
  expect(panel.text()).toContain('已更新焊接分析')
  expect(analyzeWelding).toHaveBeenCalledTimes(2)
})

test('switching applied project cancels an earlier welding analysis and excludes its result', async () => {
  const analysisResult = deferred<unknown>()
  analyzeWelding.mockImplementationOnce(() => analysisResult.promise)
  const page = await open({ ...dates, project_no: 'P01' })
  await page.click('生成分析')
  const signal = analyzeWelding.mock.lastCall?.[3]
  expect(signal?.aborted).toBe(false)
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('P02')
  await page.submit()
  expect(signal?.aborted).toBe(true)
  expect(getLatestWeldingAnalysis.mock.lastCall?.[1].project_no).toBe('P02')
  analysisResult.resolve(weldingAnalysis('错误范围的旧分析'))
  await flushPromises()
  expect(page.wrapper.get('.analysis-panel').text()).not.toContain('错误范围的旧分析')
  expect(page.button('生成分析')?.element.disabled).toBe(false)
})

test('opening a workpiece loads its jobs under the applied filters and pages inside the drawer', async () => {
  getWeldingWorkpieceJobs.mockImplementation(async (_line, query, _serial, page) => ({
    items: [job(query, `作业第 ${page} 页`, {
      stations: [{ device_no: 0, robot_no: 2 }, { device_no: 1, robot_no: 2 }],
    })],
    total: 22,
  }))
  const page = await open({ ...dates, device_no: '0', project_no: 'P01' })
  await page.wrapper.get('input[placeholder="全部项目"]').setValue('未提交项目')
  await page.wrapper.get('.welding-results tbody tr').trigger('keydown', { key: 'Enter' })
  await vi.dynamicImportSettled()
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="工件焊接作业"]')
  expect(drawer.text()).toContain('SERIAL-1')
  expect(drawer.text()).toContain('0、1')
  expect(getWeldingWorkpieceJobs).toHaveBeenCalledWith('weld-a', expect.objectContaining({
    ...dates, project_no: 'P01', device_no: 0, page: 1,
  }), 'SERIAL-1', 1, 10, expect.any(AbortSignal), undefined)
  await drawer.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('作业第 2 页')
  expect(getWeldingWorkpieceJobs.mock.lastCall?.[1].page).toBe(2)
  expect(getWeldingWorkpieceJobs.mock.lastCall?.[3]).toBe(2)
  await drawer.get('button[aria-label="第 3 页"]').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('作业第 3 页')
  expect(getWeldingWorkpieceJobs.mock.lastCall?.slice(3, 5)).toEqual([3, 10])
  expect(getWeldingWorkpieces).toHaveBeenCalledOnce()
  expect(page.router.currentRoute.value.query.page).toBe('1')
})

test('a workpiece drilldown shows loading, a retryable error, and an empty result', async () => {
  const jobsResult = deferred<unknown>()
  getWeldingWorkpieceJobs.mockImplementationOnce(() => jobsResult.promise)
    .mockResolvedValueOnce({ items: [], total: 0 })
  const page = await open()
  await page.wrapper.get('.welding-results tbody tr').trigger('click')
  await vi.dynamicImportSettled()
  await flushPromises()
  const drawer = page.wrapper.get('[aria-label="工件焊接作业"]')
  expect(drawer.text()).toContain('正在读取焊接作业')
  jobsResult.reject(new Error('来源不可用'))
  await flushPromises()
  expect(drawer.get('[role="alert"]').text()).toContain('来源不可用')
  await drawer.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(drawer.text()).toContain('当前条件下暂无焊接作业')
})

test('a disabled line stays navigable without issuing a report and links to database setup', async () => {
  const page = await open(dates, false)
  expect(getWeldingWorkpieces).not.toHaveBeenCalled()
  expect(page.wrapper.text()).toContain('焊接数据库尚未启用')
  expect(page.button('配置数据库')).toBeDefined()
  expect(page.wrapper.find('form[aria-label="焊接报表查询"]').exists()).toBe(false)
  await page.click('配置数据库')
  expect(page.router.currentRoute.value.path).toBe('/admin/settings/database')
})

test('automatically generates missing analysis for the applied range when the model is enabled', async () => {
  getWeldingWorkpieces.mockImplementationOnce(async (_kind, query) => {
    const report = data(query)
    return { ...report, meta: { ...report.meta, analysis_enabled: true } }
  })
  analyzeWelding.mockResolvedValueOnce(weldingAnalysis('自动生成的区间分析'))
  const page = await open({ ...dates, project_no: 'P01' })
  expect(analyzeWelding).toHaveBeenCalledOnce()
  expect(analyzeWelding).toHaveBeenCalledWith('jobs', expect.objectContaining({ ...dates, project_no: 'P01' }),
    '当前明细', expect.any(AbortSignal), 'weld-a', false)
  expect(page.wrapper.get('.analysis-panel').text()).toContain('自动生成的区间分析')
})
