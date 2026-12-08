import assert from 'node:assert/strict'
import { test, vi } from 'vitest'
import * as configuration from '../src/api/configuration'
import { reportCache } from '../src/api/reportCache'

const mutations = {
  saveDatabaseConfiguration: () => configuration.saveDatabaseConfiguration({ production: {}, worker: {}, file: {} }),
  saveWeldingConfiguration: () => configuration.saveWeldingConfiguration({}),
  saveDatabaseSource: () => configuration.saveDatabaseSource({
    id: 'cutting-production', name: 'Cutting production', engine: 'sqlserver',
    host: 'db.example.test', port: 1433, database: 'cutting', username: 'reader',
  }, false),
  setDatabaseSourceEnabled: () => configuration.setDatabaseSourceEnabled('cutting-production', true),
  deleteDatabaseSource: () => configuration.deleteDatabaseSource('quality'),
}

for (const [method, mutate] of Object.entries(mutations)) {
  test(`successful ${method} clears report reads and a failed save preserves them`, async t => {
    t.onTestFinished(() => reportCache.clear())
    await reportCache.read('database-runtime-test', async () => 'old')
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ detail: '保存失败' }, { status: 500 }))
      .mockResolvedValueOnce(Response.json({ success: true, data: { restart_required: false } }))
    await assert.rejects(mutate(), { message: '保存失败' })
    assert.equal(await reportCache.read('database-runtime-test', async () => 'unexpected'), 'old')
    await mutate()
    assert.equal(await reportCache.read('database-runtime-test', async () => 'new'), 'new')
  })
}
