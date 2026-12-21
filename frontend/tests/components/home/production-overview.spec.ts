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
