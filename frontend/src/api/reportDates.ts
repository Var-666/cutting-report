export function reportToday(stamp = new Date(), timeZone = 'Asia/Shanghai') {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(stamp).map(({ type, value }) => [type, value]))
  return `${parts.year}-${parts.month}-${parts.day}`
}

export function offsetReportDate(date: string, days: number) {
  return new Date(Date.parse(`${date}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10)
}

export function recentTwelveMonthStart(reportDate: string) {
  const [year, month] = String(reportDate).split('-').map(Number)
  const monthIndex = year * 12 + month - 1 - 11
  const startYear = Math.floor(monthIndex / 12)
  const startMonth = monthIndex - startYear * 12 + 1
  return `${startYear}-${String(startMonth).padStart(2, '0')}-01`
}

export function taskProductionDate(row: { production_date?: string | null; production_time?: string | null } | null | undefined, fallback = '') {
  return String(row?.production_date || row?.production_time || fallback).slice(0, 10)
}
