const DATE_PARTS = /^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?/
const TIME_PARTS = /[T\s](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?/

type DateText = string | null | undefined

function parseDateParts(value: DateText) {
  const match = value?.match(DATE_PARTS)
  if (!match) return null
  return { month: `${match[1]}年${match[2].padStart(2, '0')}月`, day: match[3] && match[3].padStart(2, '0') }
}

export function formatChineseMonth(value: DateText, fallback = '--') {
  return parseDateParts(value)?.month ?? fallback
}

export function formatChineseDate(value: DateText, fallback = '--') {
  const parts = parseDateParts(value)
  if (!parts) return fallback
  return parts.day ? `${parts.month}${parts.day}日` : parts.month
}

export function formatChineseDateTime(value: DateText | Date, fallback = '--', timeZone?: string) {
  if (value instanceof Date) {
    if (!Number.isFinite(value.getTime())) return fallback
    value = value.toISOString()
  }
  if (!value) return fallback
  if (timeZone && /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) {
    const instant = new Date(value)
    if (!Number.isFinite(instant.getTime())) return fallback
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
    }).formatToParts(instant)
    const part = (type: Intl.DateTimeFormatPartTypes) => parts.find(item => item.type === type)?.value
    return `${part('year')}年${part('month')}月${part('day')}日 ${part('hour')}:${part('minute')}:${part('second')}`
  }
  const date = formatChineseDate(value, '')
  if (!date) return fallback
  const match = value.match(TIME_PARTS)
  if (!match) return date
  const time = [match[1], match[2], match[3] || '00']
    .map((part) => String(part).padStart(2, '0'))
    .join(':')
  return `${date} ${time}`
}

export function formatUnixSeconds(value: number | null, timeZone: string) {
  return value === null ? '—' : formatChineseDateTime(new Date(value * 1000), '—', timeZone)
}

export function formatSeconds(seconds: number) {
  const total = Math.round(seconds)
  return [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60]
    .map(part => String(part).padStart(2, '0')).join(':')
}

export function formatDuration(value: unknown) {
  return value == null || !Number.isFinite(Number(value)) ? '--' : formatSeconds(Math.max(0, Number(value)))
}

export function formatTableDateValue(value: unknown, fallback = '--') {
  if (value === null || value === undefined || value === '') return fallback
  if (typeof value !== 'string') return value
  return formatChineseDateTime(value, value)
}

export function sortReportPeriods<T extends { report_date?: string | null; period_start?: string | null }>(rows: T[], direction = 'asc') {
  const factor = direction === 'desc' ? -1 : 1
  return [...rows].sort((left, right) => (
    String(left.report_date || left.period_start || '')
      .localeCompare(String(right.report_date || right.period_start || '')) * factor
  ))
}
