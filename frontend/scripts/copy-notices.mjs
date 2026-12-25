import assert from 'node:assert/strict'
import { cp, mkdir, readdir, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { createRequire } from 'node:module'

const root = fileURLToPath(new URL('..', import.meta.url))
const { dependencies } = JSON.parse(await readFile(resolve(root, 'package.json'), 'utf8'))
const echartsRequire = createRequire(createRequire(import.meta.url).resolve('echarts/package.json'))
const queryRequire = createRequire(import.meta.resolve('@tanstack/vue-query'))
const tableRequire = createRequire(import.meta.resolve('@tanstack/vue-table'))
const indirect = {
  '@tanstack/table-core': dirname(tableRequire.resolve('@tanstack/table-core/package.json')),
  '@tanstack/store': dirname(tableRequire.resolve('@tanstack/store/package.json')),
  '@tanstack/query-core': dirname(queryRequire.resolve('@tanstack/query-core/package.json')),
  zrender: dirname(echartsRequire.resolve('zrender/package.json')),
  tslib: dirname(echartsRequire.resolve('tslib')),
}
for (const name of [...Object.keys(dependencies), ...Object.keys(indirect), 'shadcn-vue']) {
  const source = indirect[name] || resolve(root, name === 'shadcn-vue' ? 'src/components/ui' : `node_modules/${name}`)
  const notices = (await readdir(source)).filter((file) => /^(LICENSE|COPYING|NOTICE)/i.test(file))
  assert.ok(notices.length, `Missing third-party notice: ${name}`)
  const destination = resolve(root, 'dist/licenses', name)
  await mkdir(destination, { recursive: true })
  for (const file of notices) await cp(resolve(source, file), resolve(destination, file), { recursive: true })
}
console.log('Third-party notices copied to dist/licenses')
