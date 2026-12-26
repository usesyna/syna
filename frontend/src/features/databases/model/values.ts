import type { InvitedPerson } from '@/features/people/invited'
import { daysBetween, isDayString, parseIso, startOfDay, toIsoDay, toIsoInstant } from './dates'
import { REFERENCE_TYPES, optionsOf } from './types'
import type {
  ComputedValue,
  DateValue,
  FileValue,
  NumberFormat,
  Property,
  RelationValue,
  Row,
  RowAgent,
  SelectOption,
} from './types'

// Formatters are costly to build and cells format thousands of values: keep one per settings.
const formatters = new Map<string, unknown>()

function cached<T>(kind: string, locale: string, options: object | undefined, make: () => T): T {
  const key = `${kind}|${locale}|${JSON.stringify(options ?? {})}`
  let formatter = formatters.get(key) as T | undefined
  if (!formatter) {
    formatter = make()
    formatters.set(key, formatter)
  }
  return formatter
}

function numberFormat(locale: string, options?: Intl.NumberFormatOptions): Intl.NumberFormat {
  return cached('number', locale, options, () => new Intl.NumberFormat(locale, options))
}

function dateFormat(locale: string, options?: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  return cached('date', locale, options, () => new Intl.DateTimeFormat(locale, options))
}

function relativeFormat(
  locale: string,
  options?: Intl.RelativeTimeFormatOptions,
): Intl.RelativeTimeFormat {
  return cached('relative', locale, options, () => new Intl.RelativeTimeFormat(locale, options))
}

/** Reads what a cell shows: names of people, the locale. */
export interface CellContext {
  locale: string
  userName: (id: string) => string | undefined
  /** Who has not joined yet, when the id is the one of an invitation. */
  invited?: (id: string) => InvitedPerson | undefined
}

const CURRENCIES: Partial<Record<NumberFormat, string>> = {
  dollar: 'USD',
  euro: 'EUR',
  pound: 'GBP',
  yen: 'JPY',
  franc: 'CHF',
}

/** A number as its property shows it: grouping, percent or a currency, and the decimals chosen. */
export function formatNumber(
  value: number,
  config: { format?: string | null; precision?: number | null },
  locale: string,
): string {
  const format = (config.format ?? 'number') as NumberFormat
  const precision = config.precision ?? null
  const digits =
    precision === null
      ? { maximumFractionDigits: 10 }
      : { minimumFractionDigits: precision, maximumFractionDigits: precision }
  const currency = CURRENCIES[format]
  if (currency) {
    return numberFormat(locale, {
      style: 'currency',
      currency,
      ...(precision === null ? {} : digits),
    }).format(value)
  }
  const grouped = format === 'number_with_commas' || format === 'percent'
  const text = numberFormat(locale, { useGrouping: grouped, ...digits }).format(value)
  return format === 'percent' ? `${text}%` : text
}

/** Full precision with the locale's decimal separator, for editing and copying. */
export function formatNumberInput(value: number, locale: string): string {
  const decimal = numberFormat(locale).format(1.5).charAt(1)
  return String(value).replace('.', decimal)
}

/**
 * Reads a number typed in the cell, in the conventions of the locale or the
 * plain dot notation: "1.234,5" in Italian, "1,234.5" in English, "12 %".
 */
export function parseNumber(text: string, locale: string): number | null {
  let cleaned = text.replace(/[\s\u00a0\u202f$€£¥%]|CHF|USD|EUR/gi, '')
  if (!cleaned) return null
  const decimal = numberFormat(locale).format(1.5).charAt(1)
  const group = decimal === ',' ? '.' : ','
  const hasDecimal = cleaned.includes(decimal)
  const hasGroup = cleaned.includes(group)
  if (hasGroup && hasDecimal) {
    cleaned = cleaned.split(group).join('').replace(decimal, '.')
  } else if (hasDecimal && decimal === ',') {
    cleaned = cleaned.replace(',', '.')
  } else if (hasGroup && group === '.' && !/^-?\d{1,3}(\.\d{3})+$/.test(cleaned)) {
    // A dot in Italian that is not a thousands separator: plain decimal notation.
  } else if (hasGroup) {
    cleaned = cleaned.split(group).join('')
  }
  if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(cleaned)) return null
  const number = Number(cleaned)
  return Number.isFinite(number) && Math.abs(number) <= 1e15 ? number : null
}

export type DateFormat = 'full' | 'short' | 'iso' | 'relative'

/** One end of a date cell as its property shows it. */
export function formatDatePart(
  value: string,
  config: { date_format?: string | null; time_format?: string | null },
  locale: string,
  now: Date = new Date(),
): string {
  const date = parseIso(value)
  const withTime = !isDayString(value)
  const format = (config.date_format ?? 'full') as DateFormat
  const hour12 = config.time_format === '12h'
  let day: string
  if (format === 'iso') {
    day = toIsoDay(date)
  } else if (format === 'short') {
    day = dateFormat(locale, {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
    }).format(date)
  } else if (format === 'relative') {
    day = relativeDay(date, locale, now)
  } else {
    day = dateFormat(locale, {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
    }).format(date)
  }
  if (!withTime) return day
  const time = dateFormat(locale, {
    hour: 'numeric',
    minute: '2-digit',
    hour12,
  }).format(date)
  return `${day} ${time}`
}

/** "Today", "Tomorrow", "In 3 days", "2 weeks ago": close days in words, others as a date. */
export function relativeDay(date: Date, locale: string, now: Date = new Date()): string {
  const days = daysBetween(startOfDay(now), startOfDay(date))
  const words = relativeFormat(locale, { numeric: 'auto' })
  if (Math.abs(days) < 7) return capitalize(words.format(days, 'day'), locale)
  if (Math.abs(days) < 35) return capitalize(words.format(Math.round(days / 7), 'week'), locale)
  return dateFormat(locale, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).format(date)
}

function capitalize(text: string, locale: string): string {
  return text.charAt(0).toLocaleUpperCase(locale) + text.slice(1)
}

export function formatDate(
  value: DateValue,
  config: { date_format?: string | null; time_format?: string | null },
  locale: string,
  now?: Date,
): string {
  const start = formatDatePart(value.start, config, locale, now)
  return value.end ? `${start} → ${formatDatePart(value.end, config, locale, now)}` : start
}

/** Reads a date typed in a cell or pasted: ISO days and instants, or the locale's own numbers. */
export function parseDateText(text: string, locale: string): DateValue | null {
  const [startText, endText] = text.split(/\s*(?:→|->)\s*/)
  const start = parseDatePart(startText ?? '', locale)
  if (!start) return null
  if (!endText) return { start, end: null }
  const end = parseDatePart(endText, locale)
  if (!end || isDayString(end) !== isDayString(start) || end < start) return { start, end: null }
  return { start, end }
}

function parseDatePart(text: string, locale: string): string | null {
  const value = text.trim()
  if (!value) return null
  if (isDayString(value)) return value
  if (/^\d{4}-\d{2}-\d{2}T/.test(value)) {
    const moment = new Date(value)
    return Number.isNaN(moment.getTime()) ? null : toIsoInstant(moment)
  }
  const numeric = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?:[ ,T]+(\d{1,2}):(\d{2}))?$/.exec(value)
  if (numeric) {
    const monthFirst = /^en-US/.test(locale) || locale === 'en'
    const [a, b] = [Number(numeric[1]), Number(numeric[2])]
    const [day, month] = monthFirst ? [b, a] : [a, b]
    let year = Number(numeric[3])
    if (year < 100) year += 2000
    const date = new Date(year, month - 1, day, Number(numeric[4] ?? 0), Number(numeric[5] ?? 0))
    if (date.getMonth() !== month - 1 || date.getDate() !== day) return null
    return numeric[4] ? toIsoInstant(date) : toIsoDay(date)
  }
  const loose = new Date(value)
  return Number.isNaN(loose.getTime()) ? null : toIsoDay(loose)
}

export function isEmptyValue(value: unknown): boolean {
  return (
    value === null ||
    value === undefined ||
    value === '' ||
    (Array.isArray(value) && value.length === 0)
  )
}

export function optionById(prop: Property, id: unknown): SelectOption | undefined {
  return optionsOf(prop).find((option) => option.id === id)
}

/** The agent a person wrote through, for a created-by or last-edited-by cell of the row. */
export function rowAgent(
  row: Partial<Pick<Row, 'created_by_agent' | 'updated_by_agent'>>,
  prop: Pick<Property, 'type'>,
): RowAgent | null {
  if (prop.type === 'created_by') return row.created_by_agent ?? null
  if (prop.type === 'last_edited_by') return row.updated_by_agent ?? null
  return null
}

/** The value of a cell, with the title of a row living outside its values. */
export function cellValue(row: Row, prop: Property): unknown {
  if (prop.type === 'title') return row.title
  return row.values[prop.id]
}

/** Relations, pages and files display their labels and are written as ids. */
export function writeValueOf(prop: Property, display: unknown): unknown {
  if (REFERENCE_TYPES.has(prop.type) && Array.isArray(display)) {
    return display.map((item) => (typeof item === 'string' ? item : (item as { id: string }).id))
  }
  return display
}

export function sameCellValue(prop: Property, a: unknown, b: unknown): boolean {
  return (
    JSON.stringify(writeValueOf(prop, a) ?? null) === JSON.stringify(writeValueOf(prop, b) ?? null)
  )
}

function computedText(value: ComputedValue | undefined, locale: string): string {
  if (!value || 'error' in value) return ''
  const inner = value.value
  if (inner === null || inner === undefined) return ''
  if (value.type === 'number' && typeof inner === 'number') return formatNumber(inner, {}, locale)
  if (value.type === 'boolean') return inner ? '✓' : ''
  if (value.type === 'date' && typeof inner === 'string') {
    return formatDatePart(inner, {}, locale)
  }
  if (Array.isArray(inner))
    return inner
      .map((item) => String(item ?? ''))
      .filter(Boolean)
      .join(', ')
  return String(inner)
}

/** A cell as plain text: what is copied, searched and read out. */
export function cellText(prop: Property, value: unknown, ctx: CellContext): string {
  switch (prop.type) {
    case 'title':
    case 'text':
    case 'url':
    case 'email':
    case 'phone':
    case 'place':
      return typeof value === 'string' ? value : ''
    case 'number':
      return typeof value === 'number' ? formatNumber(value, prop.config, ctx.locale) : ''
    case 'unique_id': {
      if (typeof value !== 'number') return ''
      const prefix = (prop.config as { prefix?: string | null }).prefix
      return prefix ? `${prefix}-${value}` : String(value)
    }
    case 'select':
    case 'status':
      return optionById(prop, value)?.name ?? ''
    case 'multi_select':
      return Array.isArray(value)
        ? value
            .map((id) => optionById(prop, id)?.name)
            .filter(Boolean)
            .join(', ')
        : ''
    case 'checkbox':
      return value === true ? '✓' : ''
    case 'date':
      return value && typeof (value as DateValue).start === 'string'
        ? formatDate(value as DateValue, prop.config, ctx.locale)
        : ''
    case 'created_time':
    case 'last_edited_time':
      return typeof value === 'string'
        ? formatDatePart(value, { date_format: 'full' }, ctx.locale)
        : ''
    case 'person':
      return Array.isArray(value)
        ? value
            .map((id) => ctx.userName(String(id)))
            .filter(Boolean)
            .join(', ')
        : ''
    case 'created_by':
    case 'last_edited_by':
      return typeof value === 'string' ? (ctx.userName(value) ?? '') : ''
    case 'files':
      return Array.isArray(value)
        ? (value as FileValue[]).map((file) => file.file_name).join(', ')
        : ''
    case 'relation':
    case 'page':
    case 'mention':
    case 'sub_pages':
    case 'pull_requests':
      return Array.isArray(value)
        ? (value as RelationValue[])
            .map((item) => item.title)
            .filter(Boolean)
            .join(', ')
        : ''
    case 'formula':
    case 'rollup':
      return computedText(value as ComputedValue | undefined, ctx.locale)
    default:
      return ''
  }
}

/** Only unique display names identify a person on the plain-text clipboard. */
export function personNameLookup(names: ReadonlyMap<string, string>) {
  const ids = new Map<string, string | null>()
  for (const [id, name] of names) {
    const key = name.trim().toLocaleLowerCase()
    ids.set(key, ids.has(key) ? null : id)
  }
  return (name: string) => ids.get(name.trim().toLocaleLowerCase())
}

/** Looks a person up by name, for pasted text. */
export interface PasteContext extends CellContext {
  /** null marks a shared name, undefined a name absent from the directory. */
  userIdByName: (name: string) => string | null | undefined
}

/**
 * The value to write for text pasted or typed into a cell; `undefined` when
 * the text does not fit the type (the cell is left as it was). Options that do
 * not exist are reported in `newOptions` so that they can be created first.
 */
export function parseCellText(
  prop: Property,
  text: string,
  ctx: PasteContext,
): { value: unknown; newOptions?: string[] } | undefined {
  const trimmed = text.trim()
  switch (prop.type) {
    case 'title':
      return { value: text.replace(/\s+/g, ' ').trim().slice(0, 255) }
    case 'text':
      return Array.from(text).length <= 10_000 ? { value: text || null } : undefined
    case 'url': {
      if (!trimmed) return { value: null }
      const scheme = /^[a-z][a-z0-9+.-]*:/i.exec(trimmed)?.[0].toLowerCase()
      if (/\s/.test(trimmed) || trimmed.length > 2048) return undefined
      if (
        scheme &&
        !['http:', 'https:', 'mailto:', 'tel:', 'ftp:'].includes(scheme) &&
        !/^[^:/]+:\d+/.test(trimmed)
      )
        return undefined
      return { value: trimmed }
    }
    case 'email':
      if (!trimmed) return { value: null }
      return trimmed.length <= 320 && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(trimmed)
        ? { value: trimmed }
        : undefined
    case 'place':
      return trimmed.length > 330 ? undefined : { value: trimmed || null }
    case 'phone':
      if (!trimmed) return { value: null }
      return /^\+?[0-9 ().\-/]{3,40}( ?(ext|x)\.? ?[0-9]{1,6})?$/.test(trimmed) &&
        trimmed.replace(/\D/g, '').length >= 3
        ? { value: trimmed }
        : undefined
    case 'number': {
      if (!trimmed) return { value: null }
      const number = parseNumber(trimmed, ctx.locale)
      return number === null ? undefined : { value: number }
    }
    case 'checkbox':
      if (/^(✓|✔|x|yes|true|1|sì|si|on|checked)$/i.test(trimmed)) return { value: true }
      if (/^(no|false|0|off|unchecked)?$/i.test(trimmed)) return { value: false }
      return undefined
    case 'date': {
      if (!trimmed) return { value: null }
      const date = parseDateText(trimmed, ctx.locale)
      if (!date || (/→|->/.test(trimmed) && !date.end)) return undefined
      for (const value of [date.start, date.end]) {
        if (value && isDayString(value)) {
          const day = new Date(value)
          if (!Number.isFinite(+day) || day.toISOString().slice(0, 10) !== value) return undefined
        }
      }
      return { value: date }
    }
    case 'select':
    case 'status': {
      if (!trimmed) return { value: null }
      const option = optionsOf(prop).find(
        (item) => item.name.toLocaleLowerCase() === trimmed.toLocaleLowerCase(),
      )
      if (option) return { value: option.id }
      if (prop.type === 'status') return undefined
      return { value: trimmed, newOptions: [trimmed] }
    }
    case 'multi_select': {
      const names = trimmed
        .split(',')
        .map((name) => name.trim())
        .filter(Boolean)
      if (names.length > 100) return undefined
      const options = optionsOf(prop)
      const values: string[] = []
      const created: string[] = []
      for (const name of names) {
        const option = options.find(
          (item) => item.name.toLocaleLowerCase() === name.toLocaleLowerCase(),
        )
        if (option) values.push(option.id)
        else {
          values.push(name)
          created.push(name)
        }
      }
      return { value: values, newOptions: created.length ? created : undefined }
    }
    case 'person': {
      if (!trimmed) return { value: [] }
      const person = ctx.userIdByName(trimmed)
      if (person === null) return undefined
      const names = trimmed
        .split(',')
        .map((name) => name.trim())
        .filter(Boolean)
      if (names.length > 100) return undefined
      const found = names.map((name) => ctx.userIdByName(name))
      // A shared name (null) still reads as a person, just not one we can pick.
      const split = found.every((id) => id !== undefined)
      // The text reads both as one full name and as several people: do not guess.
      if (person !== undefined) return split && names.length > 1 ? undefined : { value: [person] }
      return split && found.every((id) => id !== null) ? { value: found as string[] } : undefined
    }
    default:
      return undefined
  }
}

/** A value of the cell that sorts the same way the server does, for local ordering of a few rows. */
export function sortKey(prop: Property, value: unknown): string | number | null {
  if (prop.type === 'sub_pages') return Array.isArray(value) ? value.length : 0
  if (isEmptyValue(value)) return null
  switch (prop.type) {
    case 'number':
    case 'unique_id':
      return typeof value === 'number' ? value : null
    case 'checkbox':
      return value ? 1 : 0
    case 'select':
    case 'status':
      return optionsOf(prop).findIndex((option) => option.id === value)
    case 'date':
      return (value as DateValue).start
    default:
      return typeof value === 'string' ? value.toLocaleLowerCase() : JSON.stringify(value)
  }
}

/** A short, human file size. */
export function fileSize(bytes: number, locale: string): string {
  const units = ['B', 'KB', 'MB', 'GB']
  let size = bytes
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${numberFormat(locale, { maximumFractionDigits: unit ? 1 : 0 }).format(size)} ${units[unit]}`
}
