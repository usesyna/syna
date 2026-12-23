import { DATE_TYPES } from './types'
import type { GroupDatesBy, GroupKey, Property, QueryGroup } from './types'
import { parseIso, toIsoDay } from './dates'

// Longer texts are grouped by how they begin, as the server does.
const TEXT_KEY = 64

/** The first day of the dates of a group: its key is a year, a month or a day. */
function firstDay(key: string): string {
  return key.length === 4 ? `${key}-01-01` : key.length === 7 ? `${key}-01` : key
}

function dateKey(value: string, by: GroupDatesBy): string {
  const day = parseIso(value)
  if (by === 'week') day.setDate(day.getDate() - ((day.getDay() + 6) % 7))
  return toIsoDay(day).slice(0, by === 'year' ? 4 : by === 'month' ? 7 : 10)
}

function itemKey(item: unknown): string {
  return item && typeof item === 'object' && 'id' in item ? String(item.id) : String(item)
}

/** The groups a cell puts its row in. `datesBy` is given when the groups are dates. */
export function groupKeys(value: unknown, datesBy?: GroupDatesBy): Set<GroupKey> {
  if (Array.isArray(value)) return new Set(value.length ? value.map(itemKey) : [null])
  if (value == null) return new Set([null])
  if (datesBy) {
    const start = typeof value === 'object' ? (value as { start?: string }).start : String(value)
    return new Set([start ? dateKey(start, datesBy) : null])
  }
  return new Set([String(value).trim().slice(0, TEXT_KEY).trim() || null])
}

/** The value a new row takes to stand in a group; undefined when none can put it there. */
export function valueInGroup(prop: Property, key: GroupKey): unknown {
  if (key === null) return undefined
  switch (prop.type) {
    case 'multi_select':
    case 'person':
    case 'relation':
      return [key]
    case 'checkbox':
      return key === 'true'
    case 'number':
      return Number(key)
    case 'text':
      return key.length < TEXT_KEY ? key : undefined
    case 'date':
      return { start: firstDay(key), end: null }
    case 'created_time':
    case 'last_edited_time':
      return undefined
    default:
      return key
  }
}

export function newRowInGroup(prop: Property, key: GroupKey): Record<string, unknown> {
  const value = valueInGroup(prop, key)
  return value === undefined ? {} : { [prop.id]: value }
}

/** The value a row takes when it moves from one group of a property to another; undefined
 * when moving it means nothing (the day it was created is not written by people). */
export function groupValue(
  prop: Property,
  current: unknown,
  fromKey: GroupKey,
  destination: QueryGroup,
): unknown {
  const { key, relation } = destination
  if (!['multi_select', 'person', 'relation'].includes(prop.type)) {
    if (key !== null) return valueInGroup(prop, key)
    return prop.type === 'created_time' || prop.type === 'last_edited_time' ? undefined : null
  }
  const list = Array.isArray(current) ? current : []
  const without = list.filter((item) => itemKey(item) !== fromKey)
  if (key === null) return prop.type === 'relation' ? without : []
  if (without.some((item) => itemKey(item) === key)) return without
  return [...without, relation ?? key]
}

/** The dates of a group as people write them: 2026, December 2026, 21 to 27 Dec 2026. */
export function dateGroupName(key: string, by: GroupDatesBy, locale: string): string {
  const day = parseIso(firstDay(key))
  if (key.length === 4) return key
  if (key.length === 7) {
    const month = new Intl.DateTimeFormat(locale, { month: 'long', year: 'numeric' }).format(day)
    return month.charAt(0).toLocaleUpperCase(locale) + month.slice(1)
  }
  if (by !== 'week') {
    return new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(day)
  }
  const last = new Date(day)
  last.setDate(day.getDate() + 6)
  return new Intl.DateTimeFormat(locale, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).formatRange(day, last)
}

export function datesByOf(
  prop: Property | undefined,
  config: { group_dates_by: GroupDatesBy },
): GroupDatesBy | undefined {
  return prop && DATE_TYPES.has(prop.type) ? config.group_dates_by : undefined
}
