export function alarmConfidencePercent(value: unknown) {
  const number = Number(value)
  if (!Number.isFinite(number) || number < 0 || number > 1) return null
  return Math.round(number * 100)
}
