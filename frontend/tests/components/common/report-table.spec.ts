// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { defineComponent, ref } from 'vue'
import AppReportTable from '@/components/common/AppReportTable.vue'

enableAutoUnmount(afterEach)

function table() {
  const open = vi.fn()
  const rows = ref([{ id: 7, name: '焊接工件一', length: 0 }])
  const busy = ref(false)
  const page = ref(1)
  const wrapper = mount(defineComponent({
    components: { AppReportTable },
    setup: () => ({ rows, busy, page, open }),
    template: `<AppReportTable :items="rows" :total="23" :page="page" :page-size="10"
      :loading="busy" :row-key="item => item.id" summary
      :columns="[{ key: 'c0', title: '工件', fixed: 'left' }, { key: 'c1', title: '长度', render: row => row.length }, { key: 'c2', title: '操作', fixed: 'right' }]"
      @page="page = $event">
      <template #c0="{ row }">{{ row.name }}</template>
      <template #c2="{ row }"><button @click="open(row.id)">详情</button></template>
      <template #summary-c0>总计</template>
      <template #summary-c1>{{ rows.reduce((sum, row) => sum + row.length, 0) }}</template>
      <template #empty>没有工件</template>
    </AppReportTable>`,
  }), { attachTo: document.body })
  return { wrapper, rows, busy, open, page }
}

test('汇总和全文随行数据更新，点击操作使用当前记录，零值按原值显示', async () => {
  const { wrapper, rows, open } = table()
  expect(wrapper.findAll('tbody td').map(cell => cell.text())).toEqual(['焊接工件一', '0', '详情'])
  expect(wrapper.get('tfoot').text()).toBe('总计0')
  rows.value = [{ id: 8, name: '另一项很长的工件名称', length: 4.5 }]
  await flushPromises()
  expect(wrapper.get('tbody td span').attributes('title')).toBe(rows.value[0].name)
  expect(wrapper.get('tfoot').text()).toBe('总计4.5')
  await wrapper.get('tbody button').trigger('click')
  expect(open).toHaveBeenCalledWith(8)
  rows.value = []
  await flushPromises()
  expect(wrapper.get('tbody').text()).toBe('没有工件')
})

test('键盘可调整列宽，分页保留调整，加载期间禁止翻页', async () => {
  const { wrapper, busy, page } = table()
  const handle = wrapper.get('[aria-label="调整工件列宽"]')
  const width = Number(handle.attributes('aria-valuenow'))
  await handle.trigger('keydown', { key: 'ArrowRight' })
  expect(Number(handle.attributes('aria-valuenow'))).toBe(width + 16)
  await wrapper.get('button[aria-label="下一页"]').trigger('click')
  expect(page.value).toBe(2)
  expect(Number(handle.attributes('aria-valuenow'))).toBe(width + 16)
  busy.value = true
  await flushPromises()
  expect(wrapper.get('button[aria-label="下一页"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('[role="status"]').attributes('aria-label')).toBe('正在加载')
})

test('翻页回到首行并保留横向位置，Home 和双击都能取消手动列宽', async () => {
  const { wrapper } = table()
  await flushPromises()
  const scroll = wrapper.get<HTMLElement>('[data-slot="table-container"]').element
  scroll.scrollTop = 140
  scroll.scrollLeft = 48
  const handle = wrapper.get('[aria-label="调整工件列宽"]')
  const initial = handle.attributes('aria-valuenow')
  await handle.trigger('keydown', { key: 'ArrowRight' })
  expect(Number(handle.attributes('aria-valuenow'))).toBe(Number(initial) + 16)
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(scroll.scrollTop).toBe(0)
  expect(scroll.scrollLeft).toBe(48)
  expect(wrapper.get('.app-report-pagination').text()).toContain('第 11 条 · 共 23 条')
  expect(wrapper.get('[aria-current="page"]').text()).toBe('2')
  await handle.trigger('keydown', { key: 'Home' })
  expect(handle.attributes('aria-valuenow')).toBe(initial)
  await handle.trigger('keydown', { key: 'ArrowRight' })
  await handle.trigger('dblclick')
  expect(handle.attributes('aria-valuenow')).toBe(initial)
})

test('列宽足够时完整显示长名称，收窄后保留全文提示和操作空间', async () => {
  const { wrapper, rows } = table()
  const root = wrapper.getComponent(AppReportTable).element
  const cells = wrapper.findAll('tbody td')
  // jsdom 不做排版，提供实际浏览器会测得的容器和内容宽度。
  let available = 1000
  Object.defineProperty(root, 'clientWidth', { get: () => available })
  for (const [index, width] of [620, 160, 140].entries()) {
    Object.defineProperty(cells[index].get('span').element, 'scrollWidth', { value: width })
  }
  rows.value = [{ id: 7, name: '长工件名称'.repeat(10), length: 10 }]
  await flushPromises()
  const widthOf = (label: string) => Number(wrapper.get(`[aria-label="调整${label}列宽"]`).attributes('aria-valuenow'))
  expect(widthOf('工件')).toBeGreaterThanOrEqual(620)
  expect(widthOf('操作')).toBeGreaterThanOrEqual(140)
  available = 660
  rows.value = [{ ...rows.value[0], length: 11 }]
  await flushPromises()
  expect(widthOf('工件')).toBeLessThan(620)
  expect(widthOf('操作')).toBeGreaterThanOrEqual(140)
  expect(cells[0].get('span').attributes('title')).toBe(rows.value[0].name)
})
