import assert from 'node:assert/strict'
import { afterEach, beforeEach, test, vi } from 'vitest'
import { setDeviceCatalog, resetDeviceContext } from '../src/api/deviceContext.ts'
import { downloadReportPdf, waitForReport } from '../src/api/reportExport.ts'
import { downloadWelding } from '../src/api/welding.ts'
import { cuttingLine, deferred, weldingLine } from './type-fixtures'

beforeEach(() => setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01')] }))
afterEach(() => {
  resetDeviceContext()
  vi.useRealTimers()
})

test('PDF download preserves the Chinese filename and uses an authenticated request', async () => {
  const { links } = downloadEnvironment()
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    assert.equal(url, '/api/v1/reports/rpt_test/download?format=pdf&device_id=Cutter01')
    assert.equal(options?.credentials, 'same-origin')
    return new Response(new Blob(['%PDF-1.7']), { headers: {
      'Content-Type': 'application/pdf',
      'Content-Disposition': `attachment; filename*=utf-8''${encodeURIComponent('领导月报_2026-08.pdf')}`,
    } })
  })
  await downloadReportPdf('rpt_test')
  assert.equal(links[0].download, '领导月报_2026-08.pdf')
  assert.equal(links[0].clicked, true)
})

test('PDF server failures and wrong content types are reported instead of downloaded', async (t) => {
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({ detail: '浏览器未安装' }, { status: 503 }))
  await assert.rejects(downloadReportPdf('rpt_test'), { status: 503, message: '浏览器未安装' })
  fetch.mockImplementation(async () => new Response('<html>登录</html>', { headers: { 'Content-Type': 'text/html' } }))
  await assert.rejects(downloadReportPdf('rpt_test'), { message: '服务器未返回 PDF 文件，请重试' })
})

test('report polling accepts completion and propagates generation failures', async (t) => {
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({ success: true, data: { status: 'completed' } }))
  assert.equal((await waitForReport('rpt_test')).status, 'completed')
  fetch.mockImplementation(async () => Response.json({ success: true, data: { status: 'failed', error: { message: '缺少车间日报' } } }))
  await assert.rejects(waitForReport('rpt_test'), { message: '缺少车间日报' })
})

test('cancelled or timed-out polling does not keep fetching', async (t) => {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => { throw new Error('must not fetch') })
  const controller = new AbortController()
  controller.abort()
  await assert.rejects(waitForReport('rpt_test', { signal: controller.signal }), { name: 'AbortError' })
  await assert.rejects(waitForReport('rpt_test', { timeoutMs: 0 }), { message: '已停止等待进度，可在“生成与历史”查看任务或下载 PDF。' })
  assert.equal(fetchMock.mock.calls.length, 0)
})

function legacyController() {
  const controller = new AbortController()
  Object.defineProperty(controller.signal, 'throwIfAborted', { value: undefined })
  return controller
}

function downloadEnvironment() {
  const links: Array<{ clicked: boolean; removed: boolean; download?: string }> = []
  const blobs: Blob[] = []
  const revoked: string[] = []
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  vi.stubGlobal('document', {
    createElement(tag: string) {
      assert.equal(tag, 'a')
      const link = { clicked: false, removed: false, click() { this.clicked = true }, remove() { this.removed = true } }
      links.push(link)
      return link
    },
    body: { appendChild() {} },
  })
  vi.spyOn(URL, 'createObjectURL').mockImplementation(blob => {
    assert.ok(blob instanceof Blob)
    blobs.push(blob)
    return `blob:download-${blobs.length}`
  })
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(url => { revoked.push(url) })
  return { links, blobs, revoked }
}

for (const [format, mime] of [['pdf', 'application/pdf'], ['csv', 'text/csv'], ['html', 'text/html']]) {
  test(`legacy welding ${format} download works and releases its Blob URL`, async () => {
    const env = downloadEnvironment()
    const controller = legacyController()
    setDeviceCatalog({ default_device_id: 'welding', items: [weldingLine('welding')] })
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, options) => {
      assert.equal(options?.signal, controller.signal)
      assert.equal(options?.credentials, 'same-origin')
      assert.equal(new Headers(options?.headers).get('X-Production-Line'), 'welding')
      return new Response('fixture', { headers: { 'Content-Type': mime } })
    })
    await downloadWelding(`/api/v1/welding/export?format=${format}`, `report.${format}`, controller.signal)
    assert.equal(env.links[0].download, `report.${format}`)
    assert.equal(env.links[0].clicked, true)
    assert.equal(env.links[0].removed, true)
    assert.equal(env.blobs[0].type, mime)
    vi.advanceTimersByTime(59_999)
    assert.equal(env.revoked.length, 0)
    vi.advanceTimersByTime(1)
    assert.deepEqual(env.revoked, ['blob:download-1'])
  })
}

test('legacy cutting PDF download and completed polling retain cancellation checks', async () => {
  const env = downloadEnvironment()
  const controller = legacyController()
  vi.spyOn(globalThis, 'fetch').mockImplementation(async url => String(url).includes('/status')
    ? Response.json({ success: true, data: { status: 'completed' } })
    : new Response('%PDF', { headers: { 'Content-Type': 'application/pdf' } }))
  assert.equal((await waitForReport('legacy', { signal: controller.signal })).status, 'completed')
  await downloadReportPdf('legacy', { signal: controller.signal })
  assert.equal(env.links[0].clicked, true)
  vi.advanceTimersByTime(60_000)
  assert.deepEqual(env.revoked, ['blob:download-1'])
})

test('already cancelled legacy downloads and polling perform no requests or downloads', async () => {
  const env = downloadEnvironment()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => { throw new Error('must not fetch') })
  const controller = legacyController()
  controller.abort(new Error('custom abort reason'))
  for (const run of [() => downloadReportPdf('cancelled', { signal: controller.signal }), () => downloadWelding('/api/v1/welding/export', 'report.csv', controller.signal), () => waitForReport('cancelled', { signal: controller.signal })]) {
    await assert.rejects(run(), { name: 'AbortError' })
  }
  assert.equal(fetchMock.mock.calls.length, 0)
  assert.equal(env.links.length, 0)
  assert.equal(env.blobs.length, 0)
})

for (const kind of ['cutting', 'welding']) {
  for (const phase of ['response', 'blob']) {
    test(`legacy ${kind} cancellation during ${phase} prevents a late download`, async () => {
      const env = downloadEnvironment()
      const controller = legacyController()
      const heldResponse = deferred<Response>()
      const heldBlob = deferred<Blob>()
      const fixtureBlob = new Blob(['%PDF'], { type: 'application/pdf' })
      const response = new Response(fixtureBlob)
      if (phase === 'blob') vi.spyOn(response, 'blob').mockReturnValue(heldBlob.promise)
      vi.spyOn(globalThis, 'fetch').mockImplementation(async url => String(url).endsWith('/cancel')
        ? Response.json({ success: true }) : phase === 'response' ? heldResponse.promise : response)
      const pending = kind === 'cutting' ? downloadReportPdf('cancelled', { signal: controller.signal }) : downloadWelding('/api/v1/welding/export', 'report.pdf', controller.signal)
      await new Promise(resolve => setImmediate(resolve))
      controller.abort()
      if (phase === 'response') heldResponse.resolve(response)
      else heldBlob.resolve(fixtureBlob)
      await assert.rejects(pending, { name: 'AbortError' })
      assert.equal(env.blobs.length, 0)
      assert.equal(env.links.length, 0)
    })
  }
}

test('legacy welding downloads still reject unexpected file formats', async () => {
  const env = downloadEnvironment()
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({ success: true }))
  for (const format of ['csv', 'html', 'pdf']) await assert.rejects(downloadWelding('/api/v1/welding/export', `report.${format}`, legacyController().signal), { message: '服务器返回的文件格式不正确，请重试' })
  assert.equal(env.blobs.length, 0)
})
