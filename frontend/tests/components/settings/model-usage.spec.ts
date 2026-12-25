// @vitest-environment jsdom
import { resetAppState, setAdminSession, setMemberSession } from '../../fixtures/appState'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, beforeEach, describe, expect, onTestFinished, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import ModelUsageView from '@/views/ModelUsageView.vue'
import { queryClient } from '@/api/queryClient'

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
  graphic: { LinearGradient: class LinearGradient {} },
}))

enableAutoUnmount(afterEach)
beforeEach(setAdminSession)
afterEach(resetAppState)
beforeEach(() => {
  queryClient.clear()
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
  if (typeof globalThis.ResizeObserver === 'undefined') {
    vi.stubGlobal('ResizeObserver', class {
      observe() {}
      unobserve() {}
      disconnect() {}
    })
  }
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function buildSeries(count: number, withMissing = false) {
  return Array.from({ length: count }, (_, idx) => {
    const day = String(idx + 1).padStart(2, '0')
    const missing = withMissing && idx === 2
    return {
      period: `2026-12-${day}`,
      before_tracking: false,
      call_count: 10 + idx,
      metered_count: missing ? 8 + idx : 10 + idx,
      input_tokens: missing ? null : 1000 + idx * 100,
      output_tokens: missing ? null : 400 + idx * 50,
      total_tokens: missing ? null : 1400 + idx * 150,
      failed_count: idx === 1 ? 1 : 0,
      input_metered_count: missing ? 8 + idx : 10 + idx,
      output_metered_count: missing ? 8 + idx : 10 + idx,
      average_duration_ms: 2100,
      cached_tokens: 0,
      reasoning_tokens: 0,
    }
  })
}

async function mountUsage(options: { withMissing?: boolean; restartRequired?: boolean } = {}) {
  const usageCalls: string[] = []
  let savedConfig = {
    enabled: true,
    base_url: 'https://maas-api.example.com/v1',
    model: 'qwen-max-latest',
    api_key_configured: true,
    active_enabled: true,
    active_model: 'qwen-max-latest',
    restart_required: Boolean(options.restartRequired),
  }

  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname === '/api/v1/llm-usage/report') {
      usageCalls.push(url.search)
      const series = buildSeries(12, options.withMissing)
      return Response.json({
        success: true,
        data: {
          start_date: '2026-12-01',
          end_date: '2026-12-12',
          scene: '',
          granularity: 'day',
          timezone: 'Asia/Shanghai',
          summary: {
            call_count: 186,
            metered_count: options.withMissing ? 184 : 186,
            input_tokens: 18600,
            output_tokens: 8100,
            total_tokens: 26700,
            failed_count: 1,
            input_metered_count: options.withMissing ? 184 : 186,
            output_metered_count: options.withMissing ? 184 : 186,
            average_duration_ms: 2400,
            cached_tokens: 0,
            reasoning_tokens: 0,
          },
          series,
          breakdown: [
            {
              scene: 'leadership',
              model: 'qwen-max-latest',
              call_count: 120,
              metered_count: options.withMissing ? 118 : 120,
              input_tokens: 12000,
              output_tokens: 5200,
              total_tokens: 17200,
              failed_count: 1,
              input_metered_count: options.withMissing ? 118 : 120,
              output_metered_count: options.withMissing ? 118 : 120,
              average_duration_ms: 2600,
              cached_tokens: 0,
              reasoning_tokens: 0,
            },
            {
              scene: 'alarm',
              model: 'deepseek-v3',
              call_count: 66,
              metered_count: 66,
              input_tokens: 6600,
              output_tokens: 2900,
              total_tokens: 9500,
              failed_count: 0,
              input_metered_count: 66,
              output_metered_count: 66,
              average_duration_ms: 1900,
              cached_tokens: 0,
              reasoning_tokens: 0,
            },
          ],
        },
      })
    }
    if (url.pathname === '/api/v1/configuration/llm' && (!init?.method || init.method === 'GET')) {
      return Response.json({ success: true, data: savedConfig })
    }
    if (url.pathname === '/api/v1/configuration/llm' && init?.method === 'PUT') {
      const body = JSON.parse(String(init.body)) as { enabled: boolean; base_url: string; model: string }
      savedConfig = {
        ...savedConfig,
        enabled: body.enabled,
        base_url: body.base_url,
        model: body.model,
        restart_required: true,
      }
      return Response.json({ success: true, data: savedConfig })
    }
    if (url.pathname === '/api/v1/configuration/llm/models') {
      return Response.json({ success: true, data: { models: ['qwen-max-latest', 'deepseek-v3'] } })
    }
    throw new Error(`Unexpected request: ${url.pathname}`)
  })

  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: ModelUsageView }] })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body,
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  return { wrapper, view: wrapper.getComponent(ModelUsageView), usageCalls }
}

describe('ModelUsageView', () => {
  test('只授权模型用量时正常读统计，不加载管理员配置或模型目录', async () => {
    setMemberSession('model-usage')
    const { view, usageCalls } = await mountUsage()
    expect(usageCalls).toHaveLength(1)
    expect(view.find('[data-slot="status-pill"]').exists()).toBe(false)
    expect(view.find('#llm-model-id').exists()).toBe(false)
    const paths = vi.mocked(globalThis.fetch).mock.calls.map(([url]) => new URL(String(url), 'http://localhost').pathname)
    expect(paths.filter(path => path.startsWith('/api/v1/configuration'))).toEqual([])
  })

  test('默认展示用量统计，筛选草稿与已应用分离', async () => {
    const { view, usageCalls } = await mountUsage()
    expect(usageCalls).toHaveLength(1)
    expect(view.get('[data-slot="status-pill"]').text()).toContain('qwen-max-latest')

    const lastMonth = view.findAll('[data-slot="preset-btn"]').find(btn => btn.text() === '上月')
    expect(lastMonth).toBeTruthy()
    await lastMonth!.trigger('click')
    expect(usageCalls).toHaveLength(1)
    expect(view.text()).toContain('筛选尚未应用')

    await view.get('form.usage-toolbar').trigger('submit')
    await flushPromises()
    expect(usageCalls).toHaveLength(2)
  })

  test('周期汇总改变每页条数回到第一页，保留本地结果且不重新查询', async () => {
    const { view, usageCalls } = await mountUsage()
    await view.get('button[aria-label="下一页"]').trigger('click')
    const rows = () => view.findAll('section[aria-label="周期汇总"] tbody tr')
    expect(rows()).toHaveLength(2)
    const size = view.get<HTMLSelectElement>('select[aria-label="每页条数"]')
    expect(Array.from(size.element.options, option => option.value)).toEqual(['10', '20', '50'])
    await size.setValue('20')
    await flushPromises()
    expect(rows()).toHaveLength(12)
    expect(view.get('.usage-pager').text()).toContain('第 1–12 条，共 12 条')
    expect(usageCalls).toHaveLength(1)
  })

  test('周期汇总支持分页和排序，切换排序回到第一页', async () => {
    const { view } = await mountUsage()
    const periodTable = view.get('section[aria-label="周期汇总"] table')
    expect(periodTable.findAll('tbody tr')).toHaveLength(10)
    expect(view.get('.usage-pager').text()).toContain('第 1–10 条，共 12 条')

    await view.get('button[aria-label="第 2 页"]').trigger('click')
    expect(periodTable.findAll('tbody tr')).toHaveLength(2)
    expect(view.get('.usage-pager').text()).toContain('第 11–12 条，共 12 条')

    const requests = periodTable.findAll('thead th').find(th => th.text().includes('请求'))!
    await requests.get('button').trigger('click')
    expect(requests.attributes('aria-sort')).toBe('descending')
    expect(periodTable.findAll('th[aria-sort]')).toHaveLength(1)
    await requests.get('button').trigger('click')
    expect(requests.attributes('aria-sort')).toBe('ascending')
    expect(view.get('.usage-pager').text()).toContain('第 1–10 条，共 12 条')
  })

  test('缺失用量显示缺失提示与横杠，且保留模型配置待重启提示', async () => {
    const { view } = await mountUsage({ withMissing: true, restartRequired: true })
    expect(view.text()).toContain('2 次请求未返回总 token')
    expect(view.text()).toContain('缺 2')
    const periodBody = view.get('section[aria-label="周期汇总"] tbody').text()
    expect(periodBody).toContain('—')
    expect(view.get('.usage-banner').text()).toContain('需重启 Web 和 Worker 后生效')
  })

  test('从目录筛选并选择模型仅更新草稿，手动输入的模型在失焦后仍可保存', async () => {
    const { view } = await mountUsage()
    await view.get('[data-slot="status-pill"]').trigger('click')
    const input = view.get<HTMLInputElement>('#llm-model-id')
    const options = () => Array.from(document.querySelectorAll<HTMLElement>('[role="listbox"] [role="option"]'))
    const saves = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PUT')
    await input.trigger('click')
    await flushPromises()
    expect(options().map(item => item.textContent?.trim())).toEqual(['qwen-max-latest', 'deepseek-v3'])
    await input.setValue('deep')
    await flushPromises()
    expect(options().some(item => item.textContent?.includes('qwen'))).toBe(false)
    options().find(item => item.textContent?.trim() === 'deepseek-v3')!.click()
    await flushPromises()
    expect(input.element.value).toBe('deepseek-v3')
    expect(input.attributes('aria-expanded')).toBe('false')
    expect(saves()).toHaveLength(0)
    await input.setValue('private/custom-v2')
    await flushPromises()
    view.get<HTMLInputElement>('#llm-base-url').element.focus()
    await flushPromises()
    expect(input.element.value).toBe('private/custom-v2')
    await view.get('form.model-cfg__form').trigger('submit')
    await flushPromises()
    expect(saves()).toHaveLength(1)
    expect(JSON.parse(String(saves()[0][1]?.body))).toEqual({
      enabled: true, base_url: 'https://maas-api.example.com/v1', model: 'private/custom-v2',
    })
  })

  test('方向键和回车选中模型不提交表单，点击启用标签后可一起还原', async () => {
    const { view } = await mountUsage()
    await view.get('[data-slot="status-pill"]').trigger('click')
    const input = view.get<HTMLInputElement>('#llm-model-id')
    await input.trigger('click')
    await flushPromises()
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(input.element.value).toBe('deepseek-v3')
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false)
    const toggle = view.get('[role="switch"]')
    toggle.element.closest('label')!.click()
    await flushPromises()
    expect(toggle.attributes('aria-checked')).toBe('false')
    await view.findAll('button').find(btn => btn.text() === '还原')!.trigger('click')
    expect(toggle.attributes('aria-checked')).toBe('true')
    expect(input.element.value).toBe('qwen-max-latest')
  })

  test('切换至模型配置可修改、还原并保存配置', async () => {
    const { view } = await mountUsage()
    await view.get('[data-slot="status-pill"]').trigger('click')
    const modelInput = view.get<HTMLInputElement>('#llm-model-id')
    await modelInput.setValue('deepseek-v3')
    expect(view.get('.model-cfg__dirty').text()).toContain('有未保存更改')

    const tabs = view.findAll('[role="tab"]')
    await tabs[0].trigger('keydown', { key: 'Enter' })
    expect(tabs[0].attributes('aria-selected')).toBe('true')
    await tabs[1].trigger('mousedown', { button: 0 })
    expect(tabs[1].attributes('aria-selected')).toBe('true')
    expect(view.get<HTMLInputElement>('#llm-model-id').element.value).toBe('deepseek-v3')
    await view.findAll('button').find(btn => btn.text() === '还原')!.trigger('click')
    expect(modelInput.element.value).toBe('qwen-max-latest')

    await modelInput.setValue('deepseek-v3')
    await view.get('form.model-cfg__form').trigger('submit')
    await flushPromises()
    expect(view.get('[data-slot="tab-btn"]').text()).toContain('用量统计')
    expect(view.text()).toContain('需重启 Web 和 Worker 后生效')
  })
})
