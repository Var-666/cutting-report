import assert from 'node:assert/strict'
import { afterEach, test } from 'vitest'
import { createCuttingDispatchBatch, executeCuttingDispatch, getCuttingStatus, listCuttingCatalogs, listCuttingFiles, listCuttingProjects } from '../src/api/dispatch'
import { reportCache } from '../src/api/reportCache'

const originalFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = originalFetch
  reportCache.invalidate('cutting:')
})

test('directory browser requests projects, one project tree, then one catalog page', async () => {
  const calls: string[] = []
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    return Response.json({ success: true, data: { items: [], tree: [], total: 0 } })
  }

  await listCuttingProjects('君正 25900')
  await listCuttingCatalogs('project/id')
  await listCuttingFiles({
    projectId: 'project/id',
    catalogId: 'catalog/id',
    keyword: 'PK-301',
    page: 2,
    pageSize: 20,
  })

  assert.equal(calls.length, 3)
  assert.match(calls[0], /^\/api\/v1\/cutting\/projects\?/)
  assert.match(calls[0], /keyword=%E5%90%9B%E6%AD%A3\+25900/)
  assert.match(calls[0], /limit=1000/)
  assert.match(calls[1], /project_id=project%2Fid/)
  assert.match(calls[2], /catalog_id=catalog%2Fid/)
  assert.match(calls[2], /keyword=PK-301/)
  assert.match(calls[2], /page=2/)
  assert.match(calls[2], /page_size=20/)
})

test('duplicate project and catalog requests share a five-minute cache', async () => {
  const calls: string[] = []
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    return Response.json({ success: true, data: { items: [], tree: [] } })
  }

  await Promise.all([listCuttingProjects(), listCuttingProjects()])
  await Promise.all([listCuttingCatalogs('P-CACHED'), listCuttingCatalogs('P-CACHED')])
  const fileQuery = {
    projectId: 'P-CACHED',
    catalogId: 'C-CACHED',
    page: 1,
    pageSize: 20,
  }
  await Promise.all([listCuttingFiles(fileQuery), listCuttingFiles(fileQuery)])
  await listCuttingProjects()
  await listCuttingCatalogs('P-CACHED')
  await listCuttingFiles(fileQuery)

  assert.equal(calls.length, 3)
})

test('unified dispatch page loads push readiness status', async () => {
  const calls: string[] = []
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    return Response.json({ success: true, data: {} })
  }

  await getCuttingStatus('push')

  assert.equal(calls.length, 1)
  assert.match(calls[0], /^\/api\/v1\/cutting\/status\?scope=push$/)
})

test('an explicit readiness retry bypasses a cached unconfigured status', async () => {
  let requests = 0
  globalThis.fetch = async () => Response.json({ success: true, data: { can_push: ++requests > 1 } })
  assert.equal((await getCuttingStatus('push')).can_push, false)
  assert.equal((await getCuttingStatus('push')).can_push, false)
  assert.equal((await getCuttingStatus('push', { force: true })).can_push, true)
  assert.equal(requests, 2)
})

test('dispatch mutations invalidate cached file status even when execution fails', async () => {
  let reads = 0
  globalThis.fetch = async (url, options) => {
    if (options?.method === 'POST') {
      if (String(url).endsWith('/execute')) throw new Error('推送失败')
      return Response.json({ success: true, data: {} })
    }
    reads += 1
    return Response.json({ success: true, data: { items: [], total: reads } })
  }
  const query = { projectId: 'P1', catalogId: 'C1' }
  await listCuttingFiles(query)
  await listCuttingFiles(query)
  assert.equal(reads, 1)
  await createCuttingDispatchBatch({ machine_ip: '10.147.1.40', items: [] })
  await listCuttingFiles(query)
  assert.equal(reads, 2)
  await assert.rejects(executeCuttingDispatch('task1'), { message: '推送失败' })
  await listCuttingFiles(query)
  assert.equal(reads, 3)
  await listCuttingFiles(query, { force: true })
  assert.equal(reads, 4)
})
