import { expect, test } from 'vitest'
import { resolveWidths } from '@/utils/resolveTableWidths'

const rules = [
  { key: 'file', min: 176, max: 312, grow: 2 },
  { key: 'path', min: 128, max: 232, grow: 1 },
  { key: 'reason', min: 176, max: 336, grow: 2 },
]

test('弹性列按权重分配整像素，达到上限后重新分配，超宽保留外侧空白', () => {
  expect(resolveWidths(rules, 572).widths).toEqual({ file: 213, path: 146, reason: 213 })
  expect(resolveWidths(rules, 481).widths).toEqual({ file: 177, path: 128, reason: 176 })
  expect(resolveWidths(rules, 870).widths).toEqual({ file: 312, path: 222, reason: 336 })
  expect(resolveWidths(rules, 1000)).toMatchObject({ tableWidth: 880, spare: 120, overflow: 0 })
})

test('手动加宽可突破自动上限，其余列仍伸缩，操作控件下限优先于手动缩窄', () => {
  const manual = { file: 400, path: 40 }
  expect(resolveWidths(rules, 800, manual, { path: 150 }).widths).toEqual({ file: 400, path: 150, reason: 250 })
  expect(resolveWidths(rules, 700, manual, { path: 150 })).toMatchObject({ tableWidth: 726, overflow: 26 })
})

test('优先给长文本分配空间，达到内容宽度后才按权重分配余量', () => {
  const content = { file: 40, path: 80, reason: 300 }
  expect(resolveWidths(rules, 572, {}, {}, content).widths).toEqual({ file: 176, path: 128, reason: 268 })
  expect(resolveWidths(rules, 654, {}, {}, content).widths).toEqual({ file: 196, path: 138, reason: 320 })
  expect(resolveWidths(rules, 572, { reason: 200 }, {}, content).widths.reason).toBe(200)
  const long = resolveWidths(rules, 720, {}, {}, { reason: 2000 })
  expect(long.widths.reason).toBe(336)
  expect(long.tableWidth).toBe(720)
})
