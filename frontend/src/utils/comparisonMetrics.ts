export function comparisonChange(percent: number | null | undefined) {
  if (percent == null) return null
  const magnitude = Math.abs(percent)
  const direction = percent > 0 ? 'up' as const : percent < 0 ? 'down' as const : 'flat' as const
  const value = magnitude > 0 && magnitude < 0.1 ? '<0.1' : Number(magnitude.toFixed(1))
  return { significant: magnitude >= 20, value, direction }
}

export function monthlyComparisonText(percent: number | null | undefined) {
  const change = comparisonChange(percent)
  if (!change) return { text: '暂无上月对比', direction: 'flat' as const }
  const { direction, value } = change
  const text = direction === 'flat' ? '与上月持平' : `${direction === 'up' ? '↑' : '↓'} ${value}% 较上月`
  return { text, direction }
}
