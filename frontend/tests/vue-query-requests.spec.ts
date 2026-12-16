import { onlineManager } from '@tanstack/vue-query'
import { afterEach, expect, test, vi } from 'vitest'
import { executeCuttingDispatch, listCuttingMachines } from '../src/api/dispatch'
import { queryClient } from '../src/api/queryClient'
import { grantAdminAccess } from '../src/api/auth'

afterEach(() => {
  queryClient.clear()
  onlineManager.setOnline(true)
  vi.restoreAllMocks()
})

test('concurrent machine reads share one transport and only the last cancellation aborts it', async () => {
  const transport = vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise(() => {}))
  const a = new AbortController()
  const b = new AbortController()
  const first = listCuttingMachines({ signal: a.signal })
  const second = listCuttingMachines({ signal: b.signal })
  expect(transport).toHaveBeenCalledTimes(1)
  const signal = transport.mock.calls[0][1]?.signal
  a.abort()
  await expect(first).rejects.toMatchObject({ name: 'AbortError' })
  expect(signal?.aborted).toBe(false)
  b.abort()
  await expect(second).rejects.toMatchObject({ name: 'AbortError' })
  expect(signal?.aborted).toBe(true)
  expect(queryClient.getQueryCache().getAll()).toHaveLength(0)
})

test('an offline dispatch fails once and is never queued for reconnect', async () => {
  queryClient.mount()
  try {
    onlineManager.setOnline(false)
    const transport = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('offline'))
    await expect(executeCuttingDispatch('example')).rejects.toThrow()
    onlineManager.setOnline(true)
    await queryClient.resumePausedMutations()
    expect(transport).toHaveBeenCalledTimes(1)
    expect(queryClient.getMutationCache().getAll()).toHaveLength(0)
  } finally {
    queryClient.unmount()
  }
})

test('clearing the session prevents a pending dispatch from starting', async () => {
  const transport = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('unexpected'))
  const pending = executeCuttingDispatch('example')
  queryClient.clear()
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  expect(transport).not.toHaveBeenCalled()
})

test('account confirmation credentials stay out of mutation keys and variables', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ success: true, data: {} }))
  const pending = grantAdminAccess('example', 'test-secret')
  const [operation] = queryClient.getMutationCache().getAll()
  expect(operation.options.mutationKey).toEqual(['POST', expect.any(String), '/api/v1/auth/admins'])
  expect(operation.state.variables).toBeUndefined()
  await pending
  expect(queryClient.getMutationCache().getAll()).toHaveLength(0)
})

test('a read after dispatch never joins a machine lookup that predates the write', async () => {
  let finish!: (response: Response) => void
  const transport = vi.spyOn(globalThis, 'fetch')
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce(Response.json({ success: true, data: {} }))
    .mockResolvedValueOnce(Response.json({ success: true, data: { items: ['new'] } }))
  const prior = listCuttingMachines()
  await executeCuttingDispatch('example')
  const fresh = listCuttingMachines()
  finish(Response.json({ success: true, data: { items: ['old'] } }))
  expect((await prior).items).toEqual(['old'])
  expect((await fresh).items).toEqual(['new'])
  expect(transport).toHaveBeenCalledTimes(3)
})
