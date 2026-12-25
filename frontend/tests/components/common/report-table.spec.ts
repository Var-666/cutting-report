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
    template: `<AppReportTable table-id="workpieces" :items="rows" :total="23" :page="page" :page-size="10"
      :loading="busy" :row-key="item => item.id" summary
      :columns="[
        { key: 'c0', title: '工件', min: 176, max: 312, grow: 2, fixed: 'left' },
        { key: 'c1', title: '长度', min: 104, max: 144, grow: 1, render: row => row.length },
        { key: 'c2', title: '操作', min: 80, max: 80, grow: 0, fixed: 'right' },
      ]"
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

test('鼠标拖动时同步调整，松开停止，触摸拖动和键盘复位共用列宽', async () => {
  const { wrapper, busy } = table()
  const handle = wrapper.get('[aria-label="调整工件列宽"]')
  const width = () => Number(handle.attributes('aria-valuenow'))
  const initial = width()
  await handle.trigger('mousedown', { button: 0, clientX: 100 })
  document.dispatchEvent(new MouseEvent('mousemove', { clientX: 160 }))
  await flushPromises()
  expect(width()).toBe(initial + 60)
  document.dispatchEvent(new MouseEvent('mouseup', { clientX: 170 }))
  document.dispatchEvent(new MouseEvent('mousemove', { clientX: 200 }))
  await flushPromises()
  expect(width()).toBe(initial + 70)
  await handle.trigger('touchstart', { touches: [{ clientX: 170 }] })
  document.dispatchEvent(new TouchEvent('touchmove', { touches: [{ clientX: 140 } as Touch] }))
  document.dispatchEvent(new TouchEvent('touchend'))
  await flushPromises()
  expect(width()).toBe(initial + 40)
  await handle.trigger('keydown', { key: 'Home' })
  expect(width()).toBe(initial)
  busy.value = true
  await flushPromises()
  await handle.trigger('mousedown', { button: 0, clientX: 100 })
  document.dispatchEvent(new MouseEvent('mouseup', { clientX: 170 }))
  await flushPromises()
  expect(width()).toBe(initial)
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

test('正文实测宽度优先于权重，分页沿用首屏测量，复位恢复自动分配', async () => {
  const { wrapper, rows, page } = table()
  Object.defineProperty(wrapper.get('[data-slot="table-container"]').element, 'clientWidth', { value: 460 })
  const text = wrapper.get('tbody td span').element
  let measured = 380
  Object.defineProperty(text, 'scrollWidth', { get: () => measured })
  rows.value = [{ id: 7, name: '长工件名称'.repeat(8), length: 10 }]
  await flushPromises()
  const handle = wrapper.get('[aria-label="调整工件列宽"]')
  expect(handle.attributes('aria-valuenow')).toBe('276')
  await handle.trigger('keydown', { key: 'ArrowLeft' })
  expect(handle.attributes('aria-valuenow')).toBe('260')
  measured = 30
  page.value = 2
  rows.value = [{ id: 7, name: '短名', length: 9 }]
  await flushPromises()
  await handle.trigger('dblclick')
  expect(handle.attributes('aria-valuenow')).toBe('276')
  expect(text.getAttribute('title')).toBe('短名')
})

test('跨页替换长文本、空表与恢复数据不改变列宽，操作控件保留安全宽度', async () => {
  const { wrapper, rows, page } = table()
  const viewport = wrapper.get('[data-slot="table-container"]').element
  Object.defineProperty(viewport, 'clientWidth', { value: 520 })
  const cells = wrapper.findAll('tbody td')
  Object.defineProperty(cells[2].get('span').element, 'scrollWidth', { value: 140 })
  const widths = () => wrapper.findAll('[role="separator"]').map(handle => Number(handle.attributes('aria-valuenow')))
  rows.value = [{ id: 7, name: '短名称', length: 10 }]
  await flushPromises()
  const initial = widths()
  expect(initial[2]).toBeGreaterThanOrEqual(140)
  expect(initial.reduce((sum, width) => sum + width, 0)).toBe(520)
  Object.defineProperty(cells[0].get('span').element, 'scrollWidth', { value: 900 })
  page.value = 2
  rows.value = [{ id: 7, name: '长工件名称'.repeat(30), length: 11 }]
  await flushPromises()
  expect(widths()).toEqual(initial)
  expect(cells[0].get('span').attributes('title')).toBe(rows.value[0].name)
  expect(cells[1].text()).toBe('11')
  const actions = wrapper.get('[aria-label="调整操作列宽"]')
  await actions.trigger('keydown', { key: 'ArrowLeft' })
  expect(widths()[2]).toBe(initial[2])
  await wrapper.get('[aria-label="调整工件列宽"]').trigger('keydown', { key: 'ArrowRight' })
  const adjusted = widths()[0]
  rows.value = []
  await flushPromises()
  expect(widths()[0]).toBe(adjusted)
  rows.value = [{ id: 8, name: '另一工件', length: 9 }]
  await flushPromises()
  expect(widths()[0]).toBe(adjusted)
})

test('切换可见列后表头、数据、合计和空态对齐，切换业务表清除手动宽度', async () => {
  const tableId = ref('ledger')
  const visible = ref(false)
  const items = ref([{ id: 7 }])
  const wrapper = mount(defineComponent({
    components: { AppReportTable },
    setup: () => ({ tableId, visible, items }),
    template: `<AppReportTable :table-id="tableId" aria-label="工时" :paginate="false"
      :column-visibility="{ c1: visible }" :items="items" :row-key="row => row.id" summary
      :columns="[{key:'c0', title:'任务', className:'task', min:180, max:240, grow:1},
        {key:'c1', title:'编号', min:80, max:120, grow:1, render: row => 'T' + row.id}]">
      <template #c0="{row}">{{ row.id }}</template><template #summary-c0>合计</template>
    </AppReportTable>`,
  }))
  const width = () => Number(wrapper.get('[role="separator"]').attributes('aria-valuenow'))
  for (const selector of ['thead th', 'tbody td', 'tfoot td']) {
    expect(wrapper.findAll(selector)).toHaveLength(1)
    expect(wrapper.get(selector).classes()).toContain('task')
  }
  await wrapper.get('[role="separator"]').trigger('keydown', { key: 'ArrowRight' })
  expect(width()).toBe(196)
  visible.value = true
  await flushPromises()
  for (const selector of ['colgroup col', 'thead th', 'tbody td', 'tfoot td']) {
    expect(wrapper.findAll(selector)).toHaveLength(2)
  }
  expect(wrapper.findAll('tbody td').map(cell => cell.text())).toEqual(['7', 'T7'])
  expect(width()).toBe(196)
  items.value = []
  tableId.value = 'other'
  await flushPromises()
  expect(width()).toBe(180)
  expect(wrapper.get('tbody td').attributes('colspan')).toBe('2')
})
