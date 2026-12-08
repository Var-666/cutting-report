import type { PublicProductionLine } from '../src/api/generated/types.gen'

export function cuttingLine(id: string): PublicProductionLine {
  return { id, type: 'cutting', enabled: true, name: id, source_key: 'test-source',
    type_name: '切割', capabilities: ['reports'], home_path: '/admin/cutting/home' }
}

export function deferred<T>() {
  let resolve: (value: T) => void = () => { throw new Error('Request was not started') }
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}
