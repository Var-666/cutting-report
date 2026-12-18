export function deferred<T>() {
  let resolve: (value: T) => void = () => { throw new Error('Request was not started') }
  let reject: (reason: unknown) => void = () => { throw new Error('Request was not started') }
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}
