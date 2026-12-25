export type ColumnWidthRule = { key: string; min: number; max: number; grow: number }
export type WidthMap = Partial<Record<string, number>>

export const columnWidths = {
  selection: { min: 48, max: 48, grow: 0 },
  sequence: { min: 64, max: 64, grow: 0 },
  code: { min: 88, max: 144, grow: 1 },
  name: { min: 144, max: 280, grow: 2 },
  file: { min: 176, max: 312, grow: 2 },
  metric: { min: 104, max: 144, grow: 1 },
  length: { min: 128, max: 176, grow: 1 },
  month: { min: 120, max: 160, grow: 1 },
  timestamp: { min: 200, max: 200, grow: 0 },
  shortTime: { min: 144, max: 144, grow: 0 },
  status: { min: 112, max: 112, grow: 0 },
  editor: { min: 128, max: 144, grow: 1 },
  serial: { min: 200, max: 360, grow: 2 },
} as const

export function resolveWidths(
  rules: readonly ColumnWidthRule[],
  available: number,
  manual: WidthMap = {},
  controls: WidthMap = {},
  content: WidthMap = {},
  stretchBeyondCaps = true,
) {
  const space = Math.max(0, Math.floor(available))
  const columns = rules.map(({ key, min, max, grow }) => {
    if (!(min > 0 && max >= min && grow >= 0)) throw new Error(`无效的列宽规则 ${key}`)
    const floor = Math.ceil(Math.max(min, controls[key] ?? 0))
    const override = manual[key]
    const cap = Math.max(floor, Math.floor(max))
    return {
      key,
      minWidth: floor,
      width: override == null ? floor : Math.max(floor, Math.round(override)),
      cap,
      preferred: Math.min(cap, Math.ceil(content[key] ?? 0)),
      weight: override == null ? grow : 0,
    }
  })
  const sum = () => columns.reduce((n, col) => n + col.width, 0)
  // When a measured value exceeds its normal cap, keep the extra room focused
  // on those columns instead of stretching short identifier columns as well.
  const overflowColumns = columns.filter(col => col.weight > 0 && (content[col.key] ?? 0) > col.cap)
  let left = space - sum()
  // 先满足正文的实际宽度，再按原有权重分配剩余空间。
  for (const limit of ['preferred', 'cap'] as const) {
    while (left > 0) {
      const candidates = limit === 'cap' && overflowColumns.length ? overflowColumns : columns
      const open = candidates.filter(col => col.width < col[limit] && col.weight > 0)
      if (!open.length) break
      const totalWeight = open.reduce((n, col) => n + col.weight, 0)
      const capped = open.filter(col => col[limit] - col.width <= left * col.weight / totalWeight)
      if (capped.length) {
        for (const col of capped) {
          left -= col[limit] - col.width
          col.width = col[limit]
        }
        continue
      }
      // 以最大余数法分配取整后的零头，避免出现 1px 横向溢出。
      const fractions = open.map(col => {
        const part = left * col.weight / totalWeight
        col.width += Math.floor(part)
        return { col, fraction: part - Math.floor(part) }
      })
      const residual = space - sum()
      fractions.sort((a, b) => b.fraction - a.fraction)
      for (const { col } of fractions.slice(0, residual)) col.width++
      left = 0
    }
  }
  // Once normal caps are reached, use remaining space to fill the table while
  // keeping manually sized columns fixed. This keeps wide report tables aligned
  // with their container without changing the user's explicit widths.
  if (stretchBeyondCaps && left > 0) {
    const stretchable = overflowColumns.length ? overflowColumns : columns.filter(col => col.weight > 0)
    if (stretchable.length) {
      const totalWeight = stretchable.reduce((n, col) => n + col.weight, 0)
      const fractions = stretchable.map(col => {
        const part = left * col.weight / totalWeight
        col.width += Math.floor(part)
        return { col, fraction: part - Math.floor(part) }
      })
      const residual = space - sum()
      fractions.sort((a, b) => b.fraction - a.fraction)
      for (const { col } of fractions.slice(0, residual)) col.width++
      left = space - sum()
    }
  }
  const tableWidth = sum()
  return {
    widths: Object.fromEntries(columns.map(col => [col.key, col.width])) as Record<string, number>,
    minWidths: Object.fromEntries(columns.map(col => [col.key, col.minWidth])) as Record<string, number>,
    tableWidth,
    overflow: Math.max(0, tableWidth - space),
    spare: Math.max(0, space - tableWidth),
  }
}
