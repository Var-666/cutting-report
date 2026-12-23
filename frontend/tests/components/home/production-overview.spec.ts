// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import { createPinia } from 'pinia'
import HomeCuttingOverview from '@/components/home/HomeCuttingOverview.vue'
import { getProductionOverview, type ProductionOverview } from '@/api/productionOverview'
import ProductionOverviewCard from '@/components/home/ProductionOverviewCard.vue'
import type { OverviewRow } from '@/composables/useProductionOverview'

const pending: OverviewRow = {
  line: {
    id: 'L1', name: '切割线', type: 'cutting', enabled: true,
    source_key: 'cutting', type_name: '切割', capabilities: [], home_path: '/admin/home',
  },
  data: null, error: '', loading: true, preparing: false,
}

test('首次加载显示占位，后台刷新保留真实的零值和缺失值', async () => {
  const view = mount(ProductionOverviewCard, { props: { row: pending } })
  expect(view.attributes('aria-busy')).toBe('true')
  expect(view.get('[role="status"]').text()).toContain('正在读取')
  expect(view.find('[aria-label^="切割长度"]').exists()).toBe(false)
  const data = {
    metrics: [
      { title: '任务', value: 0, unit: '项', precision: 0 },
      { title: '切割长度', value: 120.7, unit: 'm', precision: 1 },
      { title: '工时', value: null, unit: 'h', precision: 1 },
    ],
    dataAsOf: null, timezone: null, stale: false, refreshing: false,
    refreshFailed: false, empty: false, preparing: false,
  }
  await view.setProps({ row: { ...pending, data, loading: false } })
  expect(view.attributes('aria-busy')).toBe('false')
  expect(view.get('[aria-label^="任务"]').text()).toContain('0')
  expect(view.get('[aria-label^="工时"]').text()).toContain('暂无数据')
  await view.setProps({ row: { ...pending, data } })
  expect(view.get('[aria-label^="切割长度"]').text()).toContain('120.7')
  expect(view.get('[role="status"]').text()).toContain('正在更新')
  await view.setProps({ row: { ...pending, data, loading: false, error: '刷新失败' } })
  await view.get('button[aria-label^="重试读取"]').trigger('click')
  expect(view.emitted('retry')).toHaveLength(1)
})

test('型材数据源未连接时仍可进入报表，首页不展示虚构产量', async () => {
  const row = {
    ...pending, loading: false,
    line: { ...pending.line, id: 'profile-cutting', name: '型材切割', type: 'profile_cutting' as const,
      home_path: '/admin/profile-cutting/reports', enabled: true, source_configured: false },
  }
  const view = mount(ProductionOverviewCard, { props: { row } })
  expect(view.get('[role="status"]').text()).toBe('数据源未连接')
  await view.get('button[aria-label="进入产线：型材切割"]').trigger('click')
  expect(view.emitted('enter')).toHaveLength(1)
})

test('切割卡片按共用刻度绘制近 7 日微柱，焊接空月显示暂无记录', async () => {
  const cuttingRow: OverviewRow = {
    ...pending,
    loading: false,
    data: {
      metrics: [
        { title: '任务数', value: 1131, unit: '项', precision: 0 },
        { title: '切割长度', value: 600, unit: '米', precision: 2 },
        { title: '任务时间', value: 1126.79, unit: '小时', precision: 2 },
      ],
      dailyTrend: [
        { date: '2026-12-01', value: 100 },
        { date: '2026-12-03', value: 300 },
      ],
      trendKind: 'daily',
      dataAsOf: '2026-12-03T13:54:00',
      timezone: null,
      stale: false,
      refreshing: false,
      refreshFailed: false,
      empty: false,
      preparing: false,
      demo: true,
    },
  }
  const cutting = mount(ProductionOverviewCard, { props: { row: cuttingRow, maxDaily: 600, showDemoBadge: false } })
  expect(cutting.text()).not.toContain('演示数据')
  expect(cutting.get('footer').text()).toContain('任务数 1,131 项')
  expect(cutting.get('footer').text()).toContain('任务时间 1,126.79 小时')
  const bars = cutting.findAll('[role="img"][aria-label$="近 7 日趋势"] > span')
  expect(bars).toHaveLength(3)
  expect(bars[1]?.attributes('title')).toBe('12-02 · 无数据')
  expect(bars[2]?.attributes('style')).toContain('height: 50%')

  await cutting.setProps({ row: { ...cuttingRow, data: {
    ...cuttingRow.data!, dataAsOf: '2026-12-20T17:30:00Z',
  } } })
  const recent = cutting.findAll('[role="img"] > span')
  expect(recent).toHaveLength(7)
  expect(recent[0].attributes('title')).toBe('12-15 · 无数据')
  expect(recent[6].attributes('title')).toBe('12-21 · 无数据')

  const weldingEmpty: OverviewRow = {
    ...pending,
    loading: false,
    line: { ...pending.line, id: 'welding', name: '小组立焊接线', type: 'welding' },
    data: {
      metrics: [
        { title: '任务数', value: 0, unit: '次', precision: 0 },
        { title: '焊接长度', value: 0, unit: '米', precision: 2 },
        { title: '任务时间', value: 0, unit: '小时', precision: 2 },
      ],
      dailyTrend: [],
      trendKind: 'daily',
      dataAsOf: '2026-12-03T13:54:00',
      timezone: 'Asia/Shanghai',
      stale: false,
      refreshing: false,
      refreshFailed: false,
      empty: true,
      preparing: false,
    },
  }
  const welding = mount(ProductionOverviewCard, { props: { row: weldingEmpty } })
  expect(welding.text()).toContain('暂无记录')
  expect(welding.get('footer').text()).toContain('任务数 0 次')
  expect(welding.get('footer').text()).toContain('任务时间 0.00 小时')
  expect(welding.find('[role="img"]').exists()).toBe(false)
})

function line(id: string, tasks: number, length: number | null, hours: number | null, overrides: Partial<ProductionOverview> = {}): OverviewRow {
  return {
    ...pending, loading: false, line: { ...pending.line, id, name: id },
    data: {
      metrics: [tasks, length, hours].map(value => ({ title: '', value, unit: '', precision: 0 })),
      dataAsOf: '2026-12-21T13:00:00+08:00', yearAgoValue: 100,
      timezone: null, stale: false, refreshing: false, refreshFailed: false,
      empty: tasks === 0, preparing: false, ...overrides,
    },
  }
}

function summary(...rows: OverviewRow[]) {
  return mount(HomeCuttingOverview, { props: { rows }, global: { plugins: [createPinia()] } })
}

test('缺测产线的任务和工时仍参与合计，空产线不把缺测变成零', async () => {
  const missing = line('B', 5, null, 3)
  const view = summary(line('A', 10, 200, 2), missing)
  expect(view.text()).toContain('15 项')
  expect(view.text()).toContain('5.0 h')
  expect(view.text()).toContain('200.00米')
  expect(view.text()).toContain('切割长度有缺测')
  expect(view.text()).not.toContain('B · 0%')
  expect(view.text()).not.toContain('较去年同期')
  await view.setProps({ rows: [line('A', 0, 0, 0), missing] })
  expect(view.text()).toContain('本月累计—')
  expect(view.text()).toContain('3.0 h')
  await view.setProps({ rows: [line('A', 1, 0, 2), line('B', 2, null, null)] })
  expect(view.text()).toContain('0.00米')
  expect(view.text()).toContain('2.0 h')
  expect(view.text()).toContain('工时有缺测')
})

test('同比使用各线同日累计，缺测、刷新中、失败或截止日不同时不报涨跌', async () => {
  const a = line('A', 10, 200, 2)
  const b = line('B', 5, 50, 3)
  const view = summary(a, b)
  expect(view.text()).toContain('25.0% 较去年同期')
  for (const row of [
    pending, { ...b, error: '失败' }, { ...b, loading: true },
    line('B', 5, 50, 3, { missingCutLengthCount: 1 }),
    line('B', 5, 50, 3, { yearAgoValue: null }),
    line('B', 5, 50, 3, { dataAsOf: '2026-12-20T12:00:00+08:00' }),
  ]) {
    await view.setProps({ rows: [a, row] })
    expect(view.text()).not.toContain('较去年同期')
  }
})

test('同比允许单条产线同期为零，合计基数为零或单线缺测时留空', async () => {
  const a = line('A', 5, 120, 3, { yearAgoValue: 100 })
  const b = line('B', 5, 30, 3, { yearAgoValue: 0 })
  const view = summary(a, b)
  expect(view.text()).toContain('50.0% 较去年同期')
  for (const yearAgoValue of [0, null]) {
    await view.setProps({ rows: [line('A', 5, 120, 3, { yearAgoValue }), b] })
    expect(view.text()).not.toContain('较去年同期')
  }
})

test('首页读取去年同期字段，旧快照不能使用整月合计兜底', async () => {
  const fetch = vi.spyOn(globalThis, 'fetch')
  try {
    for (const value of [80, undefined]) {
      fetch.mockResolvedValueOnce(Response.json({ success: true, data: {
        current_month_total: { task_count: 5, cut_length_m: 100, work_time_seconds: 7200, missing_cut_length_count: 1 },
        daily_records: [], snapshot: { data_as_of: '2026-12-21T13:00:00+08:00' },
        year_ago_total: { cut_length_m: 200 }, year_ago_to_date_cut_length_m: value,
      } }))
      const data = await getProductionOverview(pending.line, '2026-12', new AbortController().signal, true)
      expect(data.metrics[0]).toMatchObject({ title: '任务数', value: 5, unit: '项' })
      expect(data.metrics[2]).toMatchObject({ title: '任务时间', value: 2, unit: '小时' })
      expect(data.yearAgoValue).toBe(value ?? null)
      expect(data.missingCutLengthCount).toBe(1)
    }
  } finally {
    fetch.mockRestore()
  }
})

test.each([
  [10000, '与去年同期持平'],
  [10001, '↑ <0.1% 较去年同期'],
  [9999, '↓ <0.1% 较去年同期'],
  [9990, '↓ 0.1% 较去年同期'],
] as const)('去年同期 10000 米，本期 %s 米时正确区分持平与微小涨跌', (length, expected) => {
  const view = summary(line('A', 3, length, 2, { yearAgoValue: 10000 }))
  expect(view.text()).toContain(expected)
  expect(view.text()).not.toContain('0.0%')
})

test('不同产线小数相加的浮点尾差不产生虚假涨幅', () => {
  const view = summary(line('A', 1, 0.1, 1, { yearAgoValue: 0.15 }), line('B', 1, 0.2, 1, { yearAgoValue: 0.15 }))
  expect(view.text()).toContain('与去年同期持平')
})


test.each([5400, null])('型材卡按月度完工套料数和任务用时展示，时长为 %s 秒', async seconds => {
  const line = { ...pending.line, id: 'profile-cutting', type: 'profile_cutting' as const }
  const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(Response.json({ success: true, data: {
    rows: [{ period: '2026-12-01', lot_count: 3, part_count: 58, cut_length_m: 5, task_seconds: seconds, activity: { running: 3950 } }],
    meta: { report_data: { data_as_of: '2026-12-23T10:00:00+08:00' } },
  } }))
  try {
    const data = await getProductionOverview(line, '2026-12', new AbortController().signal, true)
    const card = mount(ProductionOverviewCard, { props: { row: { ...pending, line, loading: false, data } } })
    expect(card.get('footer').text()).toContain('任务数 3 份')
    expect(card.get('footer').text()).toContain(seconds === null ? '任务时间 暂无数据' : '任务时间 1.50 小时')
  } finally {
    fetch.mockRestore()
  }
})
