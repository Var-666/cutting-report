import assert from 'node:assert/strict'
import { test, vi } from 'vitest'
import type { Incident, LogRecord } from '../../src/api/generated/types.gen'
import { observeBrowserErrors, reportApiFailure, reportAsyncError } from '../../src/api/browserObservations.ts'
import { operations } from '../../src/api/operations.ts'
import { incidentExplanation, incidentLogQuery, operationFeature, operationLocation, operationMessage, operationSource, operationStages, stamp } from '../../src/components/operations/presentation.ts'

test('incident explanations describe impact and action without treating missing energy as zero', () => {
  const energy = incidentExplanation('ENERGY_TASK_DATA_QUALITY', '已结束任务缺少有效能耗读数')
  assert.ok(energy.meaning.includes('电耗或气耗读数'))
  assert.ok(energy.impact.includes('缺失值不按零'))
  assert.ok(energy.action.includes('仪表绑定、采样记录及任务起止时间'))
  assert.equal(operationStages.current_refresh, '生产统计刷新')
  const unknown = incidentExplanation('CUSTOM_FAILURE', '某业务查询失败')
  assert.equal(unknown.meaning, '某业务查询失败')
  assert.equal(unknown.impact, '')
  assert.ok(unknown.action.trim())
})

test('logs show the device, feature and known cause while handling older records with missing context', () => {
  const task: LogRecord = { id: 'log-a', timestamp: '2026-11-16T10:00:00Z', level: 'INFO',
    instance_id: 'worker-1', logger: 'app.worker', role: 'worker', component: '__main__', line_id: 'cut-a', stage: 'energy:tasks',
    message: '后台任务完成', related_kind: 'background' }
  assert.equal(operationLocation(task, [{ id: 'cut-a', name: '一号切割机' }]), '一号切割机')
  assert.equal(operationFeature(task), '任务能耗')
  assert.equal(operationMessage(task), '后台任务完成')
  assert.equal(operationFeature({ ...task, stage: 'report_snapshot_refresh' }), '统计数据更新')
  assert.equal(operationLocation({ ...task, line_id: null }, []), '未记录设备')
  assert.equal(operationLocation({ ...task, line_id: null, stage: 'database_monitor' }, []), '公共系统')
  assert.equal(operationFeature({ ...task, component: 'main', stage: 'pdm-statistics', error_code: 'HTTP_UNAVAILABLE' }), 'CSS资料统计')
  assert.equal(operationMessage({ ...task, error_code: 'HTTP_UNAVAILABLE' }), '请求暂不可用（503）')
  const browser = { ...task, component: 'services.operations_service', error_code: 'BROWSER_API' }
  assert.equal(operationFeature(browser), '页面请求')
  assert.equal(operationSource(browser), '浏览器')
  assert.equal(operationMessage(browser), '页面请求失败')
  const analysis = { ...task, stage: 'workshop', error_code: 'ANALYSIS_FAILED', exception: { type: 'LlmRequestTimeout', frames: [] } }
  assert.equal(operationFeature(analysis), '车间智能分析')
  assert.equal(operationMessage(analysis), '模型响应超时')
  assert.equal(operationMessage({ ...analysis, context: { error_type: 'AnalysisDisabled' } }), '智能分析模型未启用')
  assert.equal(stamp('2026-11-20T08:34:42Z'), '2026年11月20日 16:34:42')
  assert.equal(stamp(Date.parse('2026-11-20T08:34:42Z') / 1000), '2026年11月20日 16:34:42')
  assert.equal(stamp('invalid'), '—')
})

test('browser observations upload allowlisted summaries once and do not retry', async t => {
  const calls: Array<{ url: string; body: unknown }> = []
  const events = new EventTarget()
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    assert.equal(typeof options?.body, 'string')
    calls.push({ url: String(url), body: JSON.parse(String(options?.body)) })
    throw new Error('network failed')
  })
  vi.stubGlobal('window', events)
  const observer = observeBrowserErrors()
  t.onTestFinished(() => {
    observer.stop()
  })
  observer.vue()
  observer.vue()
  events.dispatchEvent(new Event('error'))
  reportApiFailure('/api/v1/operations/browser', 503)
  reportApiFailure('/api/v1/reports?token=private-token', 502, 'web_a1')
  reportApiFailure('/api/v1/reports', 502, 'web_second')
  const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
  const failure = new Error('private async error details')
  const cancelled = new DOMException('cancelled', 'AbortError')
  await Promise.reject(cancelled).catch(reportAsyncError)
  await Promise.reject(failure).catch(reportAsyncError)
  assert.deepEqual(logged.mock.calls, [[cancelled], [failure]])
  await Promise.resolve()
  assert.deepEqual(calls, [
    { url: '/api/v1/operations/browser', body: { kind: 'vue' } },
    { url: '/api/v1/operations/browser', body: { kind: 'javascript' } },
    { url: '/api/v1/operations/browser', body: { kind: 'api', request_id: 'web_a1' } },
    { url: '/api/v1/operations/browser', body: { kind: 'promise' } },
  ])
})

test('incident log links keep the business identity and include the verified recovery', () => {
  const event: Incident = {
    incident_id: 'incident-a', fingerprint: 'fingerprint-a', level: 'ERROR', instance_id: 'worker-1',
    line_id: null, message: 'Database probe failed', occurrences: 1, status: 'recovered',
    acknowledged_at: null, acknowledged_by: null, note: null, recovery_evidence: null,
    first_seen_at: '2026-11-16T10:00:00Z', last_seen_at: '2026-11-16T10:08:00Z',
    recovered_at: '2026-11-16T11:00:00Z', role: 'worker', component: 'database-monitor',
    resource_id: 'fault-a', source_id: 'target-a', error_code: 'DATABASE_TCP_DOWN',
    context: { related_kind: 'database-monitor' },
  }
  assert.deepEqual(incidentLogQuery(event), {
    start: '2026-11-16T09:55:00.000Z', end: '2026-11-16T11:05:00.000Z', resource_id: 'fault-a',
  })
  const mail = incidentLogQuery({ ...event, resource_id: 'mail-a', context: { related_kind: 'email', report_id: 'report-a' } })
  assert.equal(mail.resource_id, 'mail-a')
  assert.equal(mail.report_id, undefined)
  const task = incidentLogQuery({ ...event, context: { related_kind: 'background', task_id: 'task-a' } })
  assert.equal(task.task_id, 'task-a')
  const quality = incidentLogQuery({ ...event, error_code: 'ANALYSIS_DATA_QUALITY', resource_id: 'scope-id',
    context: { analysis_id: 'old-analysis', request_id: 'old-request' } })
  assert.equal(quality.resource_id, 'scope-id')
  assert.equal(quality.error_code, 'ANALYSIS_DATA_QUALITY')
  assert.equal(quality.role, undefined)
  assert.equal(quality.analysis_id, undefined)
  const historical = incidentLogQuery({ ...event, first_seen_at: '2026-01-01T10:00:00Z' })
  assert.ok(historical.start && historical.end)
  assert.equal(Date.parse(historical.end) - Date.parse(historical.start), 90 * 86400_000)
})

test('log export sends the selected filters and preserves the download coverage warning', async t => {
  const content = '{"report_id":"report-a","message":"查询异常"}\n'
  const signal = new AbortController().signal
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const request = new URL(String(url), 'https://test.invalid')
    assert.equal(request.pathname, '/api/v1/operations/logs/export')
    assert.deepEqual(Object.fromEntries(request.searchParams), { report_id: 'report-a', level: 'ERROR', keyword: '查询异常' })
    assert.equal(options?.credentials, 'same-origin')
    assert.equal(options?.signal, signal)
    return new Response(content, { headers: {
      'Content-Type': 'application/x-ndjson', 'X-Log-Coverage-Warnings': 'record_limit',
    } })
  })
  const result = await operations.exportLogs({ report_id: 'report-a', level: 'ERROR', keyword: '查询异常' }, signal)
  assert.equal(await result.blob.text(), content)
  assert.equal(result.headers.get('X-Log-Coverage-Warnings'), 'record_limit')
})
