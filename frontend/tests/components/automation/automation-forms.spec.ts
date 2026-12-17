// @vitest-environment jsdom

import { catalog, mountSettings, ok } from '../../fixtures/settings-fixtures'
import { flushPromises } from '@vue/test-utils'
import { NSelect } from 'naive-ui'
import { expect, test, vi } from 'vitest'
import { setDeviceCatalog } from '@/api/deviceContext'
import AutomationView from '@/views/AutomationView.vue'

test('automation protects the sender draft and submits the email contract', async () => {
  let submitted: object | undefined
  const configurationMethods: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.includes('/cancel')) return Response.json({})
    if (url.endsWith('/configuration')) {
      expect(init?.credentials).toBe('same-origin')
      configurationMethods.push(init?.method ?? 'GET')
    }
    if (url.endsWith('/configuration') && init?.method === 'PUT' && typeof init.body === 'string') {
      submitted = JSON.parse(init.body)
      return Response.json({ success: true, data: { message: '已保存邮件配置' } })
    }
    if (url.endsWith('/configuration')) return Response.json({ success: true, data: { smtp_from_email: 'before@example.com' } })
    if (url.endsWith('/status')) return Response.json({ success: true, data: { automation_enabled: true, smtp: { enabled: false } } })
    if (url.endsWith('/schedules') || url.includes('/deliveries?')) return Response.json({ success: true, data: { items: [], total: 0, page: 1, page_size: 10 } })
    throw new Error(`Unexpected request ${url}`)
  })
  const { wrapper } = await mountSettings(AutomationView)
  const open = wrapper.findAll('button').find(button => button.text() === '运行与邮件参数')
  if (!open) throw new Error('Configuration button is missing')
  await open.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('保存后即时生效')
  expect(wrapper.get<HTMLInputElement>('input[name="smtp_password"]').element.value).toBe('')
  const sender = wrapper.get('input[name="smtp_from_email"]')
  expect(sender.attributes('type')).toBe('email')
  expect(sender.attributes('inputmode')).toBe('email')
  await sender.setValue('reports@example.com')
  const pendingUnload = new Event('beforeunload', { cancelable: true })
  expect(window.dispatchEvent(pendingUnload)).toBe(false)
  expect((sender.element as HTMLInputElement).value).toBe('reports@example.com')
  await wrapper.get('form:has(input[name="smtp_from_email"])').trigger('submit')
  await flushPromises()
  expect(configurationMethods).toEqual(['GET', 'PUT'])
  expect(submitted).toMatchObject({ smtp_from_email: 'reports@example.com', smtp_password: null })
  expect(wrapper.text()).toContain('已保存邮件配置')
  expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(true)
})

test('automation searches schedules and refreshes the current delivery page after a pause or retry', async () => {
  let enabled = true
  let release: () => void = () => { throw new Error('Missing pause request') }
  const writes: { path: string; method?: string; body?: unknown }[] = []
  const reads = { status: 0, schedules: 0, deliveries: [] as number[] }
  const schedule = { schedule_id: 'saved', name: '每日车间报表', enabled, device_id: 'Cutter01', report_type: 'workshop',
    frequency: 'daily', run_time: '18:00', report_period: 'custom_time', recipients: ['one@example.com'] }
  setDeviceCatalog(catalog)
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'https://fixture.example')
    const path = url.pathname.split('/automation/')[1]
    if (path === 'schedules/saved' && init?.method === 'PATCH') {
      const body = JSON.parse(String(init.body))
      writes.push({ path, body })
      if (body.enabled) return Response.json({ detail: '暂时无法恢复' }, { status: 503 })
      await new Promise<void>(resolve => { release = resolve })
      enabled = false
      return ok({ enabled, next_run_at: null })
    }
    if (path?.endsWith('/retry')) { writes.push({ path }); return ok({ queued: true }) }
    if (path === 'configuration') return ok({})
    if (path === 'status') { reads.status++; return ok({ smtp: { enabled: true, configured: true } }) }
    if (path === 'schedules') { reads.schedules++; return ok({ items: [{ ...schedule, enabled }, { ...schedule, schedule_id: 'monthly', name: '月报 Summary' }] }) }
    if (path === 'deliveries') {
      const page = Number(url.searchParams.get('page'))
      reads.deliveries.push(page)
      return ok({ total: 25, page, page_size: 10, items: [
        { delivery_id: `delivery-${page}`, schedule_name: `测试邮件 ${page}`, recipients: schedule.recipients,
          recipient_results: {}, status: 'failed', last_error: '连接失败' },
        { delivery_id: 'waiting', schedule_name: '待生成分析', recipients: schedule.recipients,
          recipient_results: {}, status: 'analysis_wait', last_error: '旧报告缺少成功分析，等待重新生成' },
        { delivery_id: 'unknown', schedule_name: '邮件待核对', recipients: schedule.recipients,
          recipient_results: { 'one@example.com': { status: 'unknown' } }, status: 'unknown' },
      ] })
    }
    throw new Error(`Unexpected request ${String(input)}`)
  })
  const { wrapper } = await mountSettings(AutomationView)
  expect(wrapper.text()).toContain('生产综合报表 · 已启用切割设备')
  const schedules = wrapper.get('[aria-labelledby="automation-schedules-title"]')
  const deliveries = wrapper.get('[aria-label="邮件发送记录"]')
  const waiting = deliveries.findAll('tbody tr').find(row => row.text().includes('待生成分析'))!
  expect(waiting.text()).toContain('等待分析生成')
  expect(waiting.text()).toContain('等待重新生成')
  expect(waiting.findAll('button').map(button => button.text())).toContain('核对记录')
  expect(waiting.text()).not.toContain('重新发送')
  const unknown = deliveries.findAll('tbody tr').find(row => row.text().includes('邮件待核对'))!
  expect(unknown.text()).toContain('结果待核对')
  expect(unknown.text()).toContain('核对结果')
  const search = schedules.get('input[aria-label="任务名称关键词"]')
  await search.setValue(' summary ')
  await schedules.get('form').trigger('submit')
  expect(schedules.text()).toContain('月报 Summary')
  expect(schedules.text()).not.toContain('每日车间报表')
  await search.setValue('')
  await schedules.get('form').trigger('submit')
  await deliveries.get('button[aria-label="第 2 页"]').trigger('click')
  await flushPromises()
  const firstSchedule = () => schedules.findAll('article').find(card => card.text().includes(schedule.name))!
  const pressSchedule = (label: string) => firstSchedule().findAll('button').find(button => button.text() === label)!
  await pressSchedule('暂停').trigger('click')
  await pressSchedule('暂停').trigger('click')
  expect(firstSchedule().text()).toContain(schedule.name)
  expect(writes).toEqual([{ path: 'schedules/saved', body: { enabled: false } }])
  release()
  await flushPromises()
  await pressSchedule('恢复').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('暂时无法恢复')
  expect(pressSchedule('恢复').exists()).toBe(true)
  await deliveries.findAll('button').find(button => button.text() === '重新发送')!.trigger('click')
  await flushPromises()
  expect(writes).toEqual([
    { path: 'schedules/saved', body: { enabled: false } }, { path: 'schedules/saved', body: { enabled: true } }, { path: 'deliveries/delivery-2/retry' },
  ])
  expect(reads).toEqual({ status: 3, schedules: 3, deliveries: [1, 2, 2, 2] })
  expect(deliveries.get('[aria-current="page"]').text()).toBe('2')
})

test('the schedule drawer keeps inputs on save failure and closes after a successful retry', async () => {
  let fail = true
  const submitted: Record<string, unknown>[] = []
  setDeviceCatalog(catalog)
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.endsWith('/schedules') && init?.method === 'POST') {
      const body = JSON.parse(String(init.body))
      submitted.push(body)
      return fail ? Response.json({ detail: '任务保存失败' }, { status: 500 }) : ok({ ...body, schedule_id: 'saved' })
    }
    if (url.endsWith('/schedules') && !fail && submitted.length) return ok({ items: [{ ...submitted.at(-1), schedule_id: 'saved' }] })
    if (url.endsWith('/configuration')) return ok({})
    if (url.endsWith('/status')) return ok({ smtp: { enabled: true, configured: true } })
    return ok({ items: [], total: 0, page: 1, page_size: 10 })
  })
  const { wrapper } = await mountSettings(AutomationView)
  const press = (label: string) => wrapper.findAll('button').find(button => button.text() === label)!.trigger('click')
  await press('新建定时任务')
  const name = wrapper.get<HTMLInputElement>('input[name="schedule_name"]')
  await name.setValue('装配车间日报')
  await press('＋ 添加邮箱')
  await wrapper.get('input[aria-label="收件人邮箱"]').setValue('manager@example.com')
  await press('添加')
  const form = () => wrapper.find('form:has(input[name="schedule_name"])')
  const selectOption = async (control: string, label: string) => {
    const field = wrapper.findAllComponents({ name: 'AppSelect' }).find(select =>
      form().element.contains(select.element) && select.find(`select[name="${control}"]`).exists())!
    const select = field.getComponent(NSelect)
    const option = select.props('options')?.find(item => item.label === label)
    if (!option || !('value' in option)) throw new Error(`Missing option: ${label}`)
    select.vm.$emit('update:value', option.value)
    await flushPromises()
  }
  await selectOption('report_type', '生产综合报表')
  expect(form().text()).toContain('综合报表统计所有已启用的切割设备')
  expect(form().find('select[name="report_period"]').exists()).toBe(false)
  expect(form().find('select[name="chart_type"]').exists()).toBe(false)
  await selectOption('query_start_day', '前一日')
  await selectOption('report_type', '车间报表')
  expect(form().find('select[name="query_start_day"]').exists()).toBe(false)
  expect(form().get<HTMLSelectElement>('select[name="report_period"]').element.value).toBe('previous_day')
  await selectOption('report_type', '生产综合报表')
  const body = form().get<HTMLTextAreaElement>('textarea[name="message_body"]')
  await body.setValue('请查收本班数据。\n异常记录请核对。')
  await form().trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('任务保存失败')
  expect(form().text()).toContain('manager@example.com')
  expect(name.element.value).toBe('装配车间日报')
  expect(body.element.value).toBe('请查收本班数据。\n异常记录请核对。')
  fail = false
  await form().trigger('submit')
  await flushPromises()
  expect(wrapper.findAll('input[name="schedule_name"]').some(input => input.isVisible())).toBe(false)
  expect(submitted).toEqual([
    expect.objectContaining({ name: '装配车间日报', recipients: ['manager@example.com'],
      report_type: 'workshop', report_period: 'custom_time', query_window: { start_day: -1, start_time: '07:00', end_day: 0, end_time: '17:00', layout: 'standard' },
      message_body: '请查收本班数据。\n异常记录请核对。' }),
    expect.objectContaining({ name: '装配车间日报', recipients: ['manager@example.com'],
      report_type: 'workshop', report_period: 'custom_time', message_body: '请查收本班数据。\n异常记录请核对。' }),
  ])
  await press('编辑')
  await flushPromises()
  expect(form().get<HTMLSelectElement>('select[name="report_type"]').element.value).toBe('comprehensive')
  expect(form().get<HTMLSelectElement>('select[name="query_start_day"]').element.value).toBe('-1')
})
