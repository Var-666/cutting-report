// @vitest-environment jsdom
import assert from 'node:assert/strict'
import { afterEach, test, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { usePdmFilterOptions } from '../src/composables/usePdmFilterOptions'
import { reportCache } from '../src/api/reportCache'
import { clonePdmFilters, createPdmFilters, type PdmDocumentKind, type PdmFilterField } from '../src/utils/pdmFilters'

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

test('option preparation shares the existing cache across tables and leaves closed drafts untouched', async () => {
  const calls: { url: string; options?: RequestInit }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    calls.push({ url: String(url), options })
    return Response.json({ success: true, data: { projects: [{ value: 'p1', label: '项目一' }],
      professions: [], responsible_people: [{ value: '甲', label: '甲' }] } })
  })
  const firstDraft = ref(createPdmFilters()), secondDraft = ref(createPdmFilters())
  firstDraft.value.equipment.responsiblePeople = ['旧选择']
  const firstVisible = ref(false), secondVisible = ref(false), scope = effectScope()
  const selectors = scope.run(() => ({
    first: usePdmFilterOptions(firstDraft, firstVisible, 'equipment'),
    second: usePdmFilterOptions(secondDraft, secondVisible, 'equipment'),
  }))
  assert.ok(selectors)
  const { first, second } = selectors
  try {
    await Promise.all([first.prepare(), second.prepare()])
    assert.equal(calls.length, 1, 'identical option scopes share one request')
    assert.deepEqual(firstDraft.value.equipment.responsiblePeople, ['旧选择'])
    firstVisible.value = true
    await nextTick(); await new Promise(setImmediate)
    assert.equal(calls.length, 1, 'opening uses the prepared cache')
    assert.equal(first.status.value, 'ready')
    assert.equal(first.options.value.equipment?.projects?.[0].label, '项目一')
    assert.equal(firstDraft.value.equipment.responsiblePeople, null)
    firstDraft.value.equipment.projects = ['p1']
    await nextTick(); await new Promise(setImmediate)
    assert.equal(calls.length, 2, 'changing scope still queries its own options')
  } finally { scope.stop() }
})

test('option cache hits avoid loading flashes and new scopes keep the global project dictionary', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const requests: OptionRequest[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation((url, options) => new Promise(resolve => requests.push({ options, resolve })))
  const scope = effectScope(), draft = ref(createPdmFilters()), visible = ref(true)
  const selector = scope.run(() => usePdmFilterOptions(draft, visible, 'equipment'))
  assert.ok(selector)
  const flush = async () => { await nextTick(); await new Promise(setImmediate) }
  const complete = (index: number) => requests[index].resolve(Response.json({ success: true, data: {
    projects: [{ value: 'p1', label: '项目一' }], professions: [], responsible_people: [],
  } }))
  try {
    await flush()
    assert.equal(selector.busy.value, false)
    await vi.advanceTimersByTimeAsync(150)
    assert.equal(selector.busy.value, true)
    complete(0); await flush()
    assert.equal(selector.busy.value, false)
    draft.value.equipment.projects = ['p1']; await flush()
    assert.equal(selector.options.value.equipment, undefined, 'dependent choices remain isolated by scope')
    assert.equal(selector.projects.value?.[0].label, '项目一', 'projects are independent of scope')
    assert.equal(selector.busy.value, false)
    complete(1); await flush()
    draft.value.equipment.projects = []; await flush()
    assert.equal(requests.length, 2, 'returning to a cached combination sends no request')
    assert.equal(selector.status.value, 'ready')
    await vi.advanceTimersByTimeAsync(150)
    assert.equal(selector.busy.value, false, 'cached reads leave no loading timer behind')
    draft.value.equipment.professions = ['f1']; await flush()
    visible.value = false; await flush()
    await vi.advanceTimersByTimeAsync(150)
    assert.equal(selector.busy.value, false)
    assert.equal(requests[2].options?.signal?.aborted, true)
    complete(2); await flush()
  } finally { scope.stop() }
})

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

test('stale selector options update in place and preserve selections through automatic retries', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const urls: string[] = []
  const replies = [
    { people: ['甲', '乙'], refreshing: true },
    { people: ['甲', '乙', '丙'], refreshing: true, refresh_failed: true },
    { people: ['甲', '乙', '丙'], refreshing: false },
  ]
  vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    urls.push(String(url))
    const reply = replies.shift()
    assert.ok(reply)
    return Response.json({ success: true, data: { projects: [], professions: [],
      responsible_people: reply.people.map(value => ({ value, label: value })),
      meta: { report_data: { stale: true, ...reply } } } })
  })
  const scope = effectScope(), draft = ref(createPdmFilters()), visible = ref(true)
  const options = scope.run(() => usePdmFilterOptions(draft, visible, 'equipment'))
  assert.ok(options)
  const flush = async () => { await nextTick(); await new Promise(setImmediate) }
  try {
    await flush()
    assert.equal(draft.value.equipment.responsiblePeople, null)
    draft.value.equipment.responsiblePeople = ['乙']
    vi.advanceTimersByTime(5000); await flush()
    assert.deepEqual(draft.value.equipment.responsiblePeople, ['乙'])
    assert.equal(options.options.value.equipment?.responsible_people?.length, 3)
    assert.equal(options.status.value, 'ready')
    vi.advanceTimersByTime(5000); await flush()
    assert.equal(urls.length, 3)
    assert.doesNotMatch(urls[2], /refresh=true/)
    assert.equal(options.status.value, 'ready')
    visible.value = false; await flush()
  } finally { scope.stop() }
})

test.each<PdmDocumentKind>(['equipment', 'drawing'])('changing profession prunes only unavailable %s dependent selections', async kind => {
  const initial = { projects: [], professions: [{ value: 'f1', label: '轮机' }, { value: 'f2', label: '船体' }],
    levels: ['A', 'C'], areas: ['一区', '二区'], manufactory: ['是', '否'],
    batches: ['第一批', '第二批'], classifications: ['系统', '结构'], weights: ['I', 'II'] }
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const changed = requestFilters(options).professions.includes('f2')
    return Response.json({ success: true, data: Object.fromEntries(Object.entries(initial).map(([field, values]) =>
      [field, field === 'projects' || field === 'professions' ? values : (changed ? values.slice(1) : values).map(value => ({ value, label: value }))])) })
  })
  const draft = ref(createPdmFilters()), visible = ref(true), scope = effectScope()
  draft.value[kind].professions = ['f1']
  const fields: (Exclude<keyof typeof initial, 'projects' | 'professions'> & PdmFilterField)[] = kind === 'equipment' ? ['levels', 'areas', 'manufactory'] : ['batches', 'areas', 'classifications', 'weights']
  for (const field of fields) draft.value[kind][field] = [...initial[field]]
  const selector = scope.run(() => usePdmFilterOptions(draft, visible, kind))
  assert.ok(selector)
  const flush = async () => { await nextTick(); await new Promise(setImmediate) }
  try {
    await flush()
    for (const field of fields) assert.deepEqual(draft.value[kind][field], initial[field])
    draft.value[kind].professions = ['f2']; await flush()
    assert.equal(selector.status.value, 'ready')
    for (const field of fields) assert.deepEqual(draft.value[kind][field], initial[field].slice(1))
  } finally { scope.stop() }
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
