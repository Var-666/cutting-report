// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { catalog, file, open, projects, ready, response, selectedCount, type DispatchRead } from './dispatch-page-fixtures'
import { deferred } from '../../fixtures/type-fixtures'
import { NAutoComplete } from 'naive-ui'

test('a slow readiness check leaves the project directory and history available and failure does not erase either', async () => {
  const pending = deferred<Response>()
  const page = await open({ handlers: { status: () => pending.promise } })
  expect(page.wrapper.text()).toContain('3 个支持项目')
  expect(page.wrapper.text()).toContain('暂无派发记录')
  expect(page.reads('dispatches')).toHaveLength(1)
  expect(page.wrapper.get('[aria-label="文件派发服务状态"]').text()).toContain('正在检查')
  pending.resolve(Response.json({ detail: 'SYS_CONFIG 不可用' }, { status: 503 }))
  await flushPromises()
  expect(page.wrapper.get('[role="alert"]').text()).toContain('SYS_CONFIG 不可用')
  expect(page.wrapper.text()).toContain('3 个支持项目')
  expect(page.wrapper.text()).toContain('暂无派发记录')
})

test('a timed out readiness check can be retried without reloading the directory or enabling dispatch early', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const page = await open({ handlers: { status: (_call, attempt) => attempt === 1 ? new Promise(() => {}) : response(ready) } })
  expect(page.wrapper.get<HTMLButtonElement>('button[aria-label="批量设置参数并派发已选文件"]').element.disabled).toBe(true)
  await vi.advanceTimersByTimeAsync(30000)
  expect(page.reads('status')[0].signal?.aborted).toBe(true)
  expect(page.wrapper.get('[role="alert"]').text()).toContain('状态检查超时')
  expect(page.wrapper.text()).toContain('3 个支持项目')
  await page.click('重新检查')
  expect(page.wrapper.get('[aria-label="文件派发服务状态"]').text()).toContain('PDM 正常')
  expect(page.reads('status')).toHaveLength(2)
  expect(page.reads('projects')).toHaveLength(1)
})

test('reopening after interruption retries the directory and ignores late answers from the old activation', async () => {
  const status = deferred<Response>()
  const projectsRead = deferred<Response>()
  const page = await open({ handlers: {
    status: (_call, attempt) => attempt === 1 ? status.promise : response(ready),
    projects: (_call, attempt) => attempt === 1 ? projectsRead.promise : response({ items: projects }),
  } })
  await page.router.push('/other')
  expect(page.reads('status')[0].signal?.aborted).toBe(true)
  expect(page.reads('projects')[0].signal?.aborted).toBe(true)
  await page.router.push('/dispatch')
  await flushPromises()
  expect(page.wrapper.text()).toContain('3 个支持项目')
  expect(page.wrapper.text()).toContain('PDM 正常')
  status.resolve(response({ can_push: false, pdm: { label: '旧状态' } }))
  projectsRead.resolve(response({ items: [] }))
  await flushPromises()
  expect(page.wrapper.text()).toContain('3 个支持项目')
  expect(page.wrapper.text()).not.toContain('旧状态')
  expect(page.reads('projects')).toHaveLength(2)
})

test('a completed empty catalog stays cached after navigation and cancelled machine status cannot show stale fallback', async () => {
  const machines = deferred<Response>()
  const page = await open({ handlers: {
    projects: () => response({ items: [] }),
    machines: (_call, attempt) => attempt === 1 ? machines.promise : response({ items: [] }),
  } })
  expect(page.wrapper.text()).toContain('没有找到匹配的项目')
  await page.router.push('/other')
  expect(page.reads('machines')[0].signal?.aborted).toBe(true)
  machines.reject(new DOMException('旧机床读取取消', 'AbortError'))
  await page.router.push('/dispatch')
  await flushPromises()
  expect(page.reads('projects')).toHaveLength(1)
  expect(page.wrapper.text()).toContain('没有找到匹配的项目')
  expect(page.wrapper.text()).not.toContain('机床在线状态读取失败')
})

test('a linked project is restored without duplicating its directory root; file status follows the operation time', async () => {
  const page = await open({ query: { project_id: 'P1', source: 'notice' } })
  const tree = page.wrapper.get('[aria-label="PDM项目目录"]')
  expect(tree.text().split('扬州切割联调项目')).toHaveLength(2)
  expect(tree.text()).toContain('目录-C-P1')
  await page.click('目录-C-P1')
  const files = page.wrapper.get('[aria-label="文件查询结果"]')
  const headers = files.findAll('thead th').map(cell => cell.text())
  expect(headers.slice(-3)).toEqual(['操作时间', '派发状态', '操作'])
  expect(files.text()).toContain('已派发')
  expect(files.text()).toContain('推送完成')
  expect(files.text()).toContain('暂无记录')
  await page.wrapper.get<HTMLInputElement>('input[name="file_keyword"]').setValue('不存在')
  await page.wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(page.reads('files').at(-1)?.query.get('keyword')).toBe('不存在')
  expect(files.text()).toContain('当前目录没有匹配的文件')
  expect(page.router.currentRoute.value.query).toEqual({ project_id: 'P1', catalog_id: 'C-P1', keyword: '不存在', source: 'notice' })
})

test('a directory named after its project remains visible in the directory tree and current path', async () => {
  const name = projects[0].project_name
  const page = await open({
    query: { project_id: 'P1', catalog_id: 'leaf' },
    handlers: {
      catalogs: () => response({ tree: [{
        ...catalog('folder', name), is_project_root: false,
        children: [{ ...catalog('leaf', 'Gen指令'), parent_id: 'folder' }],
      }] }),
    },
  })
  const tree = page.wrapper.get('[aria-label="PDM项目目录"]')
  expect(tree.findAll('button').filter(button => button.text().includes(name))).toHaveLength(2)
  expect(page.wrapper.get('.selected-directory strong').text()).toBe(`${name} / ${name} / Gen指令`)
  expect(page.reads('files').at(-1)?.query.get('catalog_id')).toBe('leaf')
})

test('a shared file link restores a nested directory, format, keyword and result page without selecting files', async () => {
  const nested = { ...catalog('nested', '套料文件'), parent_id: 'root' }
  const page = await open({
    query: { project_id: 'P1', catalog_id: 'nested', keyword: '船体', file_format: '.gen', page: '2', source: 'notice' },
    handlers: {
      catalogs: () => response({ tree: [{ ...catalog('root', '建造目录'), children: [nested] }] }),
      files: ({ query }) => response({
        items: [file(`船体-${query.get('page')}`)], total: 11, page: Number(query.get('page')), page_size: 10,
        ...(query.get('page') === '1' ? { file_formats: ['.gen', '.nc'] } : {}),
      }),
    },
  })
  const files = page.wrapper.get('[aria-label="文件查询结果"]')
  expect(files.text()).toContain('船体-2.gen')
  expect(page.wrapper.get<HTMLInputElement>('input[name="file_keyword"]').element.value).toBe('船体')
  expect(page.wrapper.get('[aria-label="文件格式"]').text()).toContain('.GEN')
  expect(files.get<HTMLButtonElement>('button[aria-current="page"]').text()).toBe('2')
  expect(selectedCount(page)).toBe(0)
  expect(page.reads('files').map(call => [call.query.get('catalog_id'), call.query.get('keyword'), call.query.get('file_format'), call.query.get('page')]))
    .toEqual([['nested', '船体', '.gen', '2'], ['nested', '船体', '.gen', '1']])
})

test('project search preserves typed terms and late catalogs cannot replace the current project or file selection', async () => {
  const pending = deferred<Response>()
  const handlers = { catalogs: (call: DispatchRead) => {
    const id = call.query.get('project_id')
    return id === 'P2' ? pending.promise : response({ tree: [catalog(`C-${id}`)] })
  } }
  const page = await open({ handlers })
  const search = page.wrapper.get<HTMLInputElement>('input[name="cutting_project"]')
  await search.setValue('  cmyz0177  ')
  const suggestions = page.wrapper.getComponent(NAutoComplete)
  expect(suggestions.props('options')).toEqual([{ value: 'P1', displayLabel: '扬州切割联调项目 · CMYZ0177' }])
  await page.chooseProject('P1')
  expect(search.element.value).toBe('  cmyz0177  ')
  await page.click('目录-C-P1')
  await page.wrapper.get('[role="checkbox"][aria-label="选择文件 Z806C080A001.gen"]').trigger('click')
  expect(selectedCount(page)).toBe(1)
  await page.chooseProject('P1')
  expect(selectedCount(page)).toBe(1)
  expect(page.reads('catalogs')).toHaveLength(1)
  await page.chooseProject('P2')
  expect(selectedCount(page)).toBe(0)
  expect(page.wrapper.text()).not.toContain('Z806C080A001.gen')
  await search.setValue('备用')
  await page.chooseProject('P3')
  expect(page.reads('catalogs')[1].signal?.aborted).toBe(true)
  pending.resolve(response({ tree: [catalog('stale', '迟到目录')] }))
  await flushPromises()
  expect(page.wrapper.text()).not.toContain('迟到目录')
  expect(page.wrapper.get('[aria-label="PDM项目目录"]').text()).toContain('目录-C-P3')
  expect(search.element.value).toBe('备用')
  expect(page.router.currentRoute.value.query.project_id).toBe('P3')
})
