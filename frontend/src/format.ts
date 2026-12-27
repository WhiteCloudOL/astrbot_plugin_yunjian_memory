import { qqName } from './qq'
import { personaName } from './workspace'
import type { Identity } from './types'
import { emptyIdentity } from './types'

export function identityOf(source: Identity): Identity {
  const out = { ...emptyIdentity }
  for (const key of Object.keys(out) as (keyof Identity)[]) out[key] = source[key]
  return out
}

export function numberText(n: number | null | undefined, precision = 0) {
  return n == null || !Number.isFinite(n)
    ? '不可用'
    : n.toLocaleString('zh-CN', { maximumFractionDigits: precision })
}

export function percent(n: number | null | undefined, precision = 1) {
  return n == null || !Number.isFinite(n) ? '不可用' : numberText(n * 100, precision) + '%'
}

export function bytes(size: number) {
  if (size < 1024) return size + ' B'
  if (size < 1024 * 1024) return numberText(size / 1024, 1) + ' KB'
  if (size < 1024 ** 3) return numberText(size / 1024 ** 2, 1) + ' MB'
  return numberText(size / 1024 ** 3, 2) + ' GB'
}

export function dayText(days: number | null) {
  if (days == null) return '不衰减'
  return days > 0 && days < 1 ? numberText(days * 24, 1) + ' 小时' : numberText(days, 1) + ' 天'
}

export function inputDate(seconds = Date.now() / 1000, time = false) {
  const d = new Date(seconds * 1000)
  if (!Number.isFinite(d.getTime())) return ''
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, time ? 16 : 10)
}

export function stamp(seconds: number | null | undefined, mode: 'full' | 'date' | 'short' = 'full') {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  const date = inputDate(seconds, true)
  if (!date) return '—'
  if (mode === 'date') return date.slice(0, 10)
  if (mode === 'short') {
    const today = inputDate()
    if (date.startsWith(today)) return '今天 ' + date.slice(11)
    if (date.slice(0, 4) === today.slice(0, 4))
      return date.slice(5, 10).replace('-', '/') + ' ' + date.slice(11)
  }
  return date.replace('T', ' ')
}

// Match Timestamp in yun/admin/forms.py. Compute local limits when rendering so a
// time zone change does not leave the calendar tied to the previous location.
const lastTimestamp = Date.UTC(3000, 0, 1) / 1000
export const calendar = {
  get firstDay() {
    return inputDate(0)
  },
  get lastDay() {
    return inputDate(lastTimestamp - 1)
  },
  get firstMinute() {
    return inputDate(0, true)
  },
  get lastMinute() {
    return inputDate(lastTimestamp, true)
  },
}

export function bounds(start: string, end: string) {
  if (start && end && end < start) throw new Error('结束日期不能早于开始日期')
  const dates: { start?: number; end?: number } = {}
  // A partial local day at either end still contains valid timestamps.
  if (start) dates.start = Math.max(0, Date.parse(start + 'T00:00:00') / 1000)
  if (end) {
    const tomorrow = new Date(end + 'T00:00:00')
    tomorrow.setDate(tomorrow.getDate() + 1)
    dates.end = Math.min(lastTimestamp, tomorrow.getTime() / 1000)
  }
  return dates
}

export function memoryOwner(m: Identity) {
  return qqName(m) + ' · ' + personaName(m.persona_id) + (m.group_id ? ' · 群 ' + qqName(m, true) : '')
}

export function compact(s: string, max = 40) {
  const letters = [...s]
  return letters.length > max ? letters.slice(0, max).join('') + '…' : s
}

export function duration(ms: number) {
  return ms >= 1000 ? numberText(ms / 1000, 2) + ' s' : numberText(ms, 1) + ' ms'
}

export function chartDays(rows: { day: string }[]) {
  return rows.map(({ day }) => day.slice(5).replace('-', '/'))
}
