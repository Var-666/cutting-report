// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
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
      home_path: '/admin/profile-cutting/reports', enabled: false },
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
        { title: '任务数', value: 12, unit: '项', precision: 0 },
        { title: '切割长度', value: 600, unit: '米', precision: 2 },
        { title: '加工工时', value: 4.5, unit: '小时', precision: 2 },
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
  const bars = cutting.findAll('[role="img"][aria-label$="近 7 日趋势"] > span')
  expect(bars).toHaveLength(3)
  expect(bars[1]?.attributes('title')).toBe('12-02 · 无数据')
  expect(bars[2]?.attributes('style')).toContain('height: 50%')

  const weldingEmpty: OverviewRow = {
    ...pending,
    loading: false,
    line: { ...pending.line, id: 'welding', name: '小组立焊接线', type: 'welding' },
    data: {
      metrics: [
        { title: '作业次数', value: 0, unit: '次', precision: 0 },
        { title: '焊接长度', value: 0, unit: '米', precision: 2 },
        { title: '累计作业用时', value: 0, unit: '小时', precision: 2 },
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
  expect(welding.find('[role="img"]').exists()).toBe(false)
})
