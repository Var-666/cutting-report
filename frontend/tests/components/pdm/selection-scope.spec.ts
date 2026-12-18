// @vitest-environment jsdom
import assert from 'node:assert/strict'
import { afterEach, test, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { usePdmFilterOptions } from '@/composables/usePdmFilterOptions'
import { reportCache } from '@/api/reportCache'
import { clonePdmFilters, createPdmFilters } from '@/utils/pdmFilters'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  reportCache.clear()
})

type OptionRequest = { options?: RequestInit; resolve: (response: Response) => void }

function requestFilters(options?: RequestInit): { professions: string[]; projects: string[] } {
  assert.equal(typeof options?.body, 'string')
  return (JSON.parse(String(options?.body)) as { filters: { professions: string[]; projects: string[] } }).filters
}

test('popup option loading stays independent, cancels closed requests and ignores late responses', async () => {
  const original = globalThis.fetch
  const requests: OptionRequest[] = []
  globalThis.fetch = (url, options) => {
    if (String(url).includes('/cancel')) return Promise.resolve(new Response('{}'))
    return new Promise(resolve => requests.push({ options, resolve }))
  }
  const scope = effectScope()
  const a = ref(createPdmFilters()), b = ref(createPdmFilters())
  const showA = ref(false), showB = ref(false)
  const selectors = scope.run(() => ({
    first: usePdmFilterOptions(a, showA, 'equipment'),
    second: usePdmFilterOptions(b, showB, 'drawing'),
  }))
  assert.ok(selectors)
  const { first, second } = selectors
  const flush = async () => { await nextTick(); await new Promise(resolve => setImmediate(resolve)) }
  const complete = (request: OptionRequest, people: string[]) => request.resolve(new Response(JSON.stringify({ success: true, data: {
    projects: [], professions: [], responsible_people: people.map(value => ({ value, label: value })),
  } }), { headers: { 'Content-Type': 'application/json' } }))
  try {
    assert.equal(requests.length, 0)
    showA.value = true; await flush()
    assert.equal(requests.length, 1)
    complete(requests[0], ['甲', '乙']); await flush()
    assert.equal(a.value.equipment.responsiblePeople, null)
    assert.equal(first.status.value, 'ready')
    assert.equal(b.value.drawing.responsiblePeople, null)
    showB.value = true; await flush()
    const pending = requests[1]
    showB.value = false; await flush()
    assert.equal(pending.options?.signal?.aborted, true)
    complete(pending, ['过期人员']); await flush()
    assert.equal(b.value.drawing.responsiblePeople, null)
    showB.value = true; await flush()
    complete(requests[2], ['丙']); await flush()
    assert.equal(b.value.drawing.responsiblePeople, null)
    assert.equal(a.value.equipment.responsiblePeople, null)
    assert.equal(second.status.value, 'ready')
    showB.value = false; await flush()
    showB.value = true; await flush()
    assert.equal(requests.length, 3, 'reopening an unchanged selector reuses its valid cache')
    b.value.drawing.responsiblePeople = ['丙']
    second.retry(); await flush()
    requests[3].resolve(new Response(JSON.stringify({ detail: '模拟选项查询失败' }), { status: 502, headers: { 'Content-Type': 'application/json' } }))
    await flush()
    assert.equal(second.status.value, 'error')
    assert.equal(second.error.value, '模拟选项查询失败')
    assert.equal(second.options.value.drawing?.responsible_people?.[0].value, '丙')
    assert.deepEqual(b.value.drawing.responsiblePeople, ['丙'])
    second.retry(); await flush()
    complete(requests[4], ['丙', '丁']); await flush()
    assert.equal(second.status.value, 'ready')
    assert.deepEqual(b.value.drawing.responsiblePeople, ['丙'], 'retry retains the current selection')
    b.value.drawing.projects = ['p1']; await flush()
    assert.equal(second.options.value.drawing, undefined, 'a new scope cannot reuse unrelated options')
  } finally { scope.stop(); globalThis.fetch = original }
})

test('popup retains valid selected professions and clears only unavailable ones after project changes', async () => {
  const original = globalThis.fetch
  globalThis.fetch = async (url, options) => {
    if (String(url).includes('/cancel')) return new Response('{}')
    const filters = requestFilters(options)
    return new Response(JSON.stringify({ success: true, data: {
      projects: ['p1', 'p2', 'p3'].map(value => ({ value, label: value })),
      professions: (filters.projects.includes('p3') ? [] : ['f1', 'f2']).map(value => ({ value, label: value })),
      responsible_people: [],
    } }), { headers: { 'Content-Type': 'application/json' } })
  }
  const draft = ref(createPdmFilters()), visible = ref(true), scope = effectScope()
  draft.value.equipment.professions = ['f2']
  const flush = async () => { await nextTick(); await new Promise(resolve => setImmediate(resolve)) }
  scope.run(() => usePdmFilterOptions(draft, visible, 'equipment'))
  try {
    await flush()
    draft.value.equipment.projects = ['p1']; await flush()
    assert.deepEqual(draft.value.equipment.professions, ['f2'])
    draft.value.equipment.projects = ['p3']; await flush()
    assert.deepEqual(draft.value.equipment.projects, ['p3'])
    assert.deepEqual(draft.value.equipment.professions, [])
  } finally { scope.stop(); globalThis.fetch = original }
})

test('every popup opening selects all owners while cancelling leaves applied conditions unchanged', async () => {
  const original = globalThis.fetch
  globalThis.fetch = async () => new Response(JSON.stringify({ success: true, data: {
    projects: [], professions: [], responsible_people: ['甲', '乙'].map(value => ({ value, label: value })),
  } }), { headers: { 'Content-Type': 'application/json' } })
  const applied = createPdmFilters(); applied.equipment.responsiblePeople = ['甲']
  const draft = ref(clonePdmFilters(applied)), visible = ref(true), scope = effectScope()
  const flush = async () => { await nextTick(); await new Promise(resolve => setImmediate(resolve)) }
  scope.run(() => usePdmFilterOptions(draft, visible, 'equipment'))
  try {
    await flush()
    assert.equal(draft.value.equipment.responsiblePeople, null)
    draft.value.equipment.responsiblePeople = ['甲']
    draft.value.equipment.types = ['设备技术协议-按设备统计']; await flush()
    assert.equal(draft.value.equipment.responsiblePeople, null)
    visible.value = false; await flush()
    draft.value = clonePdmFilters(applied)
    visible.value = true; await flush()
    assert.equal(draft.value.equipment.responsiblePeople, null)
    assert.deepEqual(applied.equipment.types, [])
    assert.deepEqual(applied.equipment.responsiblePeople, ['甲'])
  } finally { scope.stop(); globalThis.fetch = original }
})
