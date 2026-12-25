// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import WeldingWorkpieceTable from '@/components/welding/WeldingWorkpieceTable.vue'
import type { WeldingWorkpieceRow } from '@/api/generated/types.gen'

test('工件表移除详情列后仍可点击或按键打开对应的作业', async () => {
  const item: WeldingWorkpieceRow = {
    serial_number: 'W001', project_no: 'A01', project_name: '甲板', project_status: 'linked',
    end_time: '2026-12-23T08:10:00', weld_length_m: 3.5, working_hours: 0.5, job_count: 2,
  }
  const view = mount(WeldingWorkpieceTable, { props: { items: [item], total: 1 } })
  const row = view.get('tbody tr')
  expect(view.findAll('th').at(-1)?.text()).toBe('作业数')
  expect(row.findAll('td').at(-1)?.text()).toBe('2')
  expect(row.find('button').exists()).toBe(false)
  await row.trigger('click')
  await row.trigger('keydown', { key: 'Enter' })
  await row.trigger('keydown', { key: ' ' })
  expect(view.emitted('open')).toEqual([[item], [item], [item]])
  view.unmount()
})

test('同一流水号的不同项目按独立行显示', () => {
  const rows: WeldingWorkpieceRow[] = [
    {
      serial_number: 'W-DUP', project_no: 'A01', project_name: '甲板', project_status: 'linked',
      end_time: '2026-12-23T08:10:00', weld_length_m: 1, working_hours: 0.2, job_count: 1,
    },
    {
      serial_number: 'W-DUP', project_no: 'A02', project_name: '舱壁', project_status: 'linked',
      end_time: '2026-12-23T08:10:00', weld_length_m: 2, working_hours: 0.3, job_count: 0,
    },
  ]
  const view = mount(WeldingWorkpieceTable, { props: { items: rows, total: rows.length } })
  expect(view.findAll('tbody tr')).toHaveLength(2)
  expect(view.findAll('tbody tr').map(row => row.findAll('td').at(1)?.text())).toEqual(['A01', 'A02'])
  view.unmount()
})
