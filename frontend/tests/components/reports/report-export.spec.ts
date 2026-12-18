import assert from 'node:assert/strict'
import { afterEach, beforeEach, test, vi } from 'vitest'
import { setDeviceCatalog, resetDeviceContext } from '@/api/deviceContext.ts'
import { downloadReport, waitForReport } from '@/api/reportExport.ts'
import { cuttingLine, deferred, weldingLine } from '../../fixtures/type-fixtures'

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
  await downloadReport('rpt_test', 'pdf')
  assert.equal(links[0].download, '领导月报_2026-08.pdf')
  assert.equal(links[0].clicked, true)
})

test('PDF downloads reject server failures once and never save HTML or JSON', async () => {
  const env = downloadEnvironment()
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({ detail: '浏览器未安装' }, { status: 503 }))
  await assert.rejects(downloadReport('rpt_test', 'pdf'), { status: 503, message: '浏览器未安装' })
  assert.equal(fetch.mock.calls.length, 1)
  for (const response of [new Response('<html>登录</html>', { headers: { 'Content-Type': 'text/html' } }), Response.json({ success: true })]) {
    fetch.mockResolvedValueOnce(response)
    await assert.rejects(downloadReport('rpt_test', 'pdf'), { message: '服务器未返回 PDF 文件，请重试' })
  }
  assert.equal(env.blobs.length, 0)
  assert.equal(env.links.length, 0)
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
  await assert.rejects(waitForReport('rpt_test', { timeoutMs: 0 }), { message: '等待超时，请稍后继续下载。' })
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

test('archived welding PDF respects the selected line and releases its Blob URL without native throwIfAborted', async () => {
  const env = downloadEnvironment()
  const controller = legacyController()
  setDeviceCatalog({ default_device_id: 'Cutter01', items: [cuttingLine('Cutter01'), weldingLine('welding')] })
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    assert.equal(options?.signal, controller.signal)
    assert.equal(options?.credentials, 'same-origin')
    assert.equal(new Headers(options?.headers).get('X-Production-Line'), 'welding')
    return String(url).includes('/status')
      ? Response.json({ success: true, data: { status: 'completed' } })
      : new Response('%PDF', { headers: { 'Content-Type': 'application/pdf' } })
  })
  const options = { signal: controller.signal, deviceId: 'welding' }
  assert.equal((await waitForReport('report', options)).status, 'completed')
  await downloadReport('report', 'pdf', options)
  assert.equal(env.links[0].download, 'report.pdf')
  assert.equal(env.links[0].clicked, true)
  assert.equal(env.links[0].removed, true)
  assert.equal(env.blobs[0].type, 'application/pdf')
  vi.advanceTimersByTime(59_999)
  assert.equal(env.revoked.length, 0)
  vi.advanceTimersByTime(1)
  assert.deepEqual(env.revoked, ['blob:download-1'])
})

test('already cancelled legacy downloads and polling perform no requests or downloads', async () => {
  const env = downloadEnvironment()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => { throw new Error('must not fetch') })
  const controller = legacyController()
  controller.abort(new Error('custom abort reason'))
  for (const run of [() => downloadReport('cancelled', 'pdf', { signal: controller.signal }), () => waitForReport('cancelled', { signal: controller.signal })]) {
    await assert.rejects(run(), { name: 'AbortError' })
  }
  assert.equal(fetchMock.mock.calls.length, 0)
  assert.equal(env.links.length, 0)
  assert.equal(env.blobs.length, 0)
})

for (const phase of ['response', 'blob']) {
  test(`archived PDF cancellation during ${phase} prevents a late download`, async () => {
    const env = downloadEnvironment()
    const controller = legacyController()
    const heldResponse = deferred<Response>()
    const heldBlob = deferred<Blob>()
    const fixtureBlob = new Blob(['%PDF'], { type: 'application/pdf' })
    const response = new Response(fixtureBlob)
    if (phase === 'blob') vi.spyOn(response, 'blob').mockReturnValue(heldBlob.promise)
    vi.spyOn(globalThis, 'fetch').mockImplementation(async url => String(url).endsWith('/cancel')
      ? Response.json({ success: true }) : phase === 'response' ? heldResponse.promise : response)
    const pending = downloadReport('cancelled', 'pdf', { signal: controller.signal })
    await new Promise(resolve => setImmediate(resolve))
    controller.abort()
    if (phase === 'response') heldResponse.resolve(response)
    else heldBlob.resolve(fixtureBlob)
    await assert.rejects(pending, { name: 'AbortError' })
    assert.equal(env.blobs.length, 0)
    assert.equal(env.links.length, 0)
  })
}

test('HTML downloads require an attachment and use the archived filename', async () => {
  const env = downloadEnvironment()
  const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response('<html>登录</html>', {
    headers: { 'Content-Type': 'text/html' },
  })).mockResolvedValueOnce(new Response('<html>报表</html>', { headers: {
    'Content-Type': 'text/html; charset=utf-8',
    'Content-Disposition': `attachment; filename*=utf-8''${encodeURIComponent('焊接报表.html')}`,
  } }))
  await assert.rejects(downloadReport('rpt_test', 'html'), { message: '服务器未返回 HTML 文件，请重试' })
  assert.equal(env.links.length, 0)
  await downloadReport('rpt_test', 'html')
  assert.equal(fetch.mock.calls[1][0], '/api/v1/reports/rpt_test/download?format=html&device_id=Cutter01')
  assert.equal(env.links[0].download, '焊接报表.html')
  assert.ok(env.links[0].clicked)
})
