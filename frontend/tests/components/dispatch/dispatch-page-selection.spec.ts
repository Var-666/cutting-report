// @vitest-environment jsdom

import { flushPromises } from '@vue/test-utils'
import { expect, test } from 'vitest'
import { catalog, file, open, projects, response, selectedCount } from './dispatch-page-fixtures'
import { deferred } from '../../fixtures/type-fixtures'
import DispatchBatchDialog from '@/components/dispatch/DispatchBatchDialog.vue'

test('machine options show names and addresses while keeping the raw IP as the dispatch value', async () => {
  const page = await open({ query: { project_id: 'P1' }, handlers: {
    'dispatches/batch': () => response({ items: [{ document_id: 'Z806C080A001', status: 'duplicate' }] }),
  } })
  await page.click('目录-C-P1')
  await page.wrapper.get<HTMLButtonElement>('button[aria-label="派发 Z806C080A001.gen"]').trigger('click')
  await flushPromises()
  const batch = page.wrapper.getComponent(DispatchBatchDialog)
  const machine = batch.findAllComponents({ name: 'AppSelect' }).find(control => control.findAll('option').some(option => option.text().includes('20kW')))
  if (!machine) throw new Error('Missing machine selector')
  const options = machine.findAll('option').map(option => [option.attributes('value'), option.text()])
  expect(options).toEqual(expect.arrayContaining([
    ['10.147.1.40', expect.stringContaining('20kW 切割机')],
    ['10.147.1.38', expect.stringContaining('30kW 切割机')],
    ['10.147.1.85', expect.stringContaining('40kW 切割机 · 10.147.1.85')],
    ['10.147.1.41', expect.stringContaining('其他机床')],
    ['10.147.1.42', expect.stringContaining('未命名机床')],
  ]))
  machine.vm.$emit('update:modelValue', '10.147.1.41')
  await flushPromises()
  expect(batch.props('machineIp')).toBe('10.147.1.41')
  machine.vm.$emit('update:modelValue', '10.147.1.85')
  await flushPromises()
  await page.click('确认派发')
  expect(JSON.parse(String(page.reads('dispatches/batch')[0].body))).toMatchObject({ machine_ip: '10.147.1.85' })
})

test('directory-wide selection shows progress and selects available files across pages', async () => {
  const pending = deferred<Response>()
  const page = await open({ query: { project_id: 'P1' }, handlers: {
    files(call) {
      if (call.query.get('page_size') === '100') return pending.promise
      return response({ items: [file('first')], page: 1, page_size: 10, total: 11 })
    },
  } })
  await page.click('目录-C-P1')
  await page.wrapper.get('[role="checkbox"][aria-label="全选当前目录所有分页的可派发文件"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.text()).toContain('正在选择所有分页的文件')
  expect(page.reads('files').at(-1)?.query.get('page_size')).toBe('100')
  pending.resolve(response({ items: [file('first'), file('off-page'), { ...file('unavailable'), path_available: false }], total: 3 }))
  await flushPromises()
  expect(selectedCount(page)).toBe(2)
  expect(page.wrapper.text()).not.toContain('正在选择所有分页的文件')
  expect(page.wrapper.get('[role="checkbox"][aria-label="全选当前目录所有分页的可派发文件"]').attributes('aria-checked')).toBe('true')
})

test('directory format filtering covers all pages and resets selection and scope', async () => {
  const gen = Array.from({ length: 11 }, (_, index) => file(`gen-${index + 1}`))
  const nc = { ...file('nc-only'), document_no: 'nc-only', normalized_path: 'files/nc-only.NC', file_format: '.nc' }
  let failNc = true
  const page = await open({ handlers: {
    projects: () => response({ items: projects.map(project => ({ ...project, ship_no: null })) }),
    catalogs: () => response({ tree: [catalog('mixed', '混合格式'), catalog('single', '单一格式')] }),
    files({ query }) {
      const mixed = query.get('catalog_id') === 'mixed'
      const format = query.get('file_format')
      if (format === '.nc' && failNc) {
        failNc = false
        return Response.json({ detail: '临时读取失败' }, { status: 503 })
      }
      const files = mixed ? (format === '.gen' ? gen : format === '.nc' ? [nc] : [nc, ...gen]) : gen.slice(0, 1)
      const matches = files.filter(item => item.document_no.includes(query.get('keyword') || ''))
      const current = Number(query.get('page'))
      const pageSize = Number(query.get('page_size'))
      return response({ items: matches.slice((current - 1) * pageSize, current * pageSize), total: matches.length,
        file_formats: mixed ? ['.gen', '.nc'] : ['.gen'] })
    },
  } })
  await page.click('混合格式')
  expect(page.wrapper.findAll('.file-extension').map(cell => cell.text())).toContain('.NC')
  expect(page.wrapper.text()).not.toContain('命名检查')
  await page.wrapper.get('[aria-label="选择文件 nc-only"]').trigger('click')
  expect(selectedCount(page)).toBe(1)

  const keyword = page.wrapper.get<HTMLInputElement>('input[name="file_keyword"]')
  await keyword.setValue('nc-only')
  expect(page.wrapper.text()).toContain('关键词待应用')
  expect(selectedCount(page)).toBe(1)
  expect(page.wrapper.get<HTMLButtonElement>('button[aria-label="派发 nc-only"]').element.disabled).toBe(true)
  expect(page.wrapper.get('[aria-label="全选当前目录所有分页的可派发文件"]').attributes('aria-disabled')).toBe('true')
  const format = page.wrapper.get('[role="combobox"][aria-label="文件格式"]')
  await format.trigger('keydown', { key: 'Enter' })
  expect(format.attributes('aria-expanded')).toBe('true')
  await format.trigger('keydown', { key: 'ArrowDown' })
  await format.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(page.reads('files').at(-1)?.query.get('file_format')).toBe('.gen')
  expect(page.reads('files').at(-1)?.query.get('keyword') || '').toBe('')
  expect(keyword.element.value).toBe('nc-only')
  await keyword.setValue('')
  expect(page.wrapper.findAll('.file-extension').map(cell => cell.text())).not.toContain('.NC')
  expect(selectedCount(page)).toBe(0)
  await page.wrapper.get('[aria-label="全选当前目录所有分页的可派发文件"]').trigger('click')
  await flushPromises()
  expect(page.reads('files').at(-1)?.query.get('file_format')).toBe('.gen')
  expect(selectedCount(page)).toBe(11)

  await format.trigger('keydown', { key: 'Enter' })
  await format.trigger('keydown', { key: 'ArrowDown' })
  await format.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(page.wrapper.get('[role="alert"]').text()).toContain('文件读取失败')
  expect(format.text()).toContain('.GEN')
  expect(selectedCount(page)).toBe(11)
  expect(page.wrapper.get<HTMLButtonElement>('button[aria-label="派发 gen-1.gen"]').element.disabled).toBe(false)
  await page.click('重试')
  expect(page.reads('files').at(-1)?.query.get('file_format')).toBe('.nc')
  expect(page.wrapper.findAll('.file-extension').map(cell => cell.text())).toContain('.NC')
  expect(selectedCount(page)).toBe(0)
  await page.wrapper.get<HTMLButtonElement>('button[aria-label="派发 nc-only"]').trigger('click')
  await flushPromises()
  expect(page.wrapper.getComponent(DispatchBatchDialog).text()).toContain('文件派发确认')
  expect(page.wrapper.getComponent(DispatchBatchDialog).text()).toContain('全部文件 · .NC')
  await page.click('取消')
  await page.wrapper.get<HTMLInputElement>('input[name="file_keyword"]').setValue('不存在')
  await page.click('查询')
  expect(page.wrapper.text()).toContain('当前目录没有匹配的文件')

  await page.click('单一格式')
  expect(page.reads('files').at(-1)?.query.has('file_format')).toBe(false)
  expect(page.wrapper.find('[role="combobox"][aria-label="文件格式"]').exists()).toBe(false)
  expect(selectedCount(page)).toBe(0)
})

test('manual directory search refreshes the visible page and cross-page selection', async () => {
  let version = 'v1'
  const page = await open({ handlers: {
    files({ query }) {
      const items = Array.from({ length: 11 }, (_, index) => ({
        ...file('instruction-' + index), version_id: version, version,
      }))
      const pageSize = Number(query.get('page_size'))
      return response({ items: items.slice(0, pageSize), total: items.length, file_formats: ['.gen'] })
    },
  } })
  await page.click('目录-C-P1')
  const selectAll = page.wrapper.get('[aria-label="全选当前目录所有分页的可派发文件"]')
  await selectAll.trigger('click')
  await flushPromises()
  expect(selectedCount(page)).toBe(11)
  expect(page.reads('files')).toHaveLength(2)

  await page.click('清空选择')
  version = 'v2'
  await selectAll.trigger('click')
  await flushPromises()
  expect(page.wrapper.text()).toContain('文件清单已更新，请点击查询后重新全选')
  expect(selectedCount(page)).toBe(0)
  expect(page.reads('files')).toHaveLength(3)

  await page.click('查询')
  expect(page.reads('files')).toHaveLength(4)
  expect(page.wrapper.text()).toContain('v2')
  expect(selectedCount(page)).toBe(0)
  await selectAll.trigger('click')
  await flushPromises()
  expect(page.reads('files')).toHaveLength(5)
  await page.click('设置参数并派发')
  const items = page.wrapper.getComponent(DispatchBatchDialog).props('pushBatch')?.items ?? []
  expect(items).toHaveLength(11)
  expect(items.every(item => item.versionId === 'v2')).toBe(true)
})

test('returning to dispatch clears a removed machine instead of targeting a different one', async () => {
  const page = await open({ query: { project_id: 'P1' }, handlers: {
    machines: (_, attempt) => response({ items: [
      { machine_ip: attempt === 1 ? '10.147.1.85' : '10.147.1.38', online: true },
    ] }),
  } })
  await page.click('目录-C-P1')
  await page.router.push('/other')
  await page.router.push('/dispatch?project_id=P1&catalog_id=C-P1')
  await flushPromises()
  await page.wrapper.get('button[aria-label="派发 Z806C080A001.gen"]').trigger('click')
  await flushPromises()
  const batch = page.wrapper.getComponent(DispatchBatchDialog)
  expect(page.reads('machines')).toHaveLength(2)
  expect(batch.props('machineIp')).toBe('')
  expect(batch.get<HTMLButtonElement>('button.primary').element.disabled).toBe(true)
})
