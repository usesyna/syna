import type { Schemas } from '@/api/client'
import type { Property, PropertyType } from './types'
import { formatDatePart, formatNumber } from './values'

export type CalculationResult = Schemas['DatabaseCalculation']
export type Calculations = Schemas['DatabaseCalculations']

const GENERIC = [
  'count',
  'count_values',
  'count_unique',
  'count_empty',
  'percent_empty',
  'percent_not_empty',
] as const
const NUMERIC = ['sum', 'average', 'median', 'min', 'max', 'range'] as const
const TEMPORAL = ['earliest', 'latest', 'range'] as const

export type CalculationFunction =
  (typeof GENERIC)[number] | (typeof NUMERIC)[number] | (typeof TEMPORAL)[number]

const NUMBER_TYPES: ReadonlySet<PropertyType> = new Set(['number', 'unique_id'])
const DATE_TYPES: ReadonlySet<PropertyType> = new Set(['date', 'created_time', 'last_edited_time'])
const COMPUTED: ReadonlySet<PropertyType> = new Set(['formula', 'rollup'])

/** The calculations that fit a type of property, in the order the menu lists them (as the server's). */
export function calculationsFor(type: PropertyType): CalculationFunction[] {
  if (COMPUTED.has(type)) return [...GENERIC, ...NUMERIC, 'earliest', 'latest']
  if (NUMBER_TYPES.has(type)) return [...GENERIC, ...NUMERIC]
  if (DATE_TYPES.has(type)) return [...GENERIC, ...TEMPORAL]
  return [...GENERIC]
}

/** Whether a function is one of the calculations a property of this type takes. */
export function isCalculation(type: PropertyType, value: string): value is CalculationFunction {
  return (calculationsFor(type) as string[]).includes(value)
}

/** The calculations of a view that still apply to the properties it has: the others are left out. */
export function usableCalculations(
  saved: Record<string, string> | null | undefined,
  properties: Property[],
): Record<string, string> {
  const known = new Map(properties.map((prop) => [prop.id, prop]))
  const usable: Record<string, string> = {}
  for (const [id, fn] of Object.entries(saved ?? {})) {
    const prop = known.get(id)
    if (prop && isCalculation(prop.type, fn)) usable[id] = fn
  }
  return usable
}

/** The map to save after choosing (or removing, with "none") the calculation of one property. */
export function withCalculation(
  current: Record<string, string>,
  propertyId: string,
  fn: CalculationFunction | 'none',
): Record<string, string> {
  const next = { ...current }
  if (fn === 'none') delete next[propertyId]
  else next[propertyId] = fn
  return next
}

/** The group a result belongs to, by its key. */
export function groupResults(
  calculations: Calculations | undefined,
  key: string | null,
): CalculationResult[] | undefined {
  return calculations?.groups?.find((group) => group.key === key)?.results
}

export type Shown =
  | { kind: 'value'; text: string; unit?: 'days' }
  /** Too large to compute: a calm sentence, never a partial number. */
  | { kind: 'too_large' }
  /** Nothing to show: no value to calculate from, or the function does not fit. */
  | { kind: 'none' }

/**
 * A result as the column shows it: numbers formatted like the column, dates
 * like its date format, counts as plain numbers, percentages with a sign.
 */
export function showCalculation(
  result: CalculationResult,
  prop: Pick<Property, 'type' | 'config'>,
  locale: string,
): Shown {
  if (result.code === 'too_large') return { kind: 'too_large' }
  if (result.error || result.value === null || result.value === undefined) return { kind: 'none' }
  const fn = result.function
  const value = result.value
  if (fn === 'earliest' || fn === 'latest') {
    if (typeof value !== 'string') return { kind: 'none' }
    return { kind: 'value', text: formatDatePart(value, prop.config, locale) }
  }
  if (typeof value !== 'number') return { kind: 'none' }
  if (fn === 'percent_empty' || fn === 'percent_not_empty') {
    const text = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)
    return { kind: 'value', text: `${text}%` }
  }
  const isCount = fn === 'count' || fn === 'count_values' || fn === 'count_unique'
  if (isCount || fn === 'count_empty') {
    return { kind: 'value', text: new Intl.NumberFormat(locale).format(value) }
  }
  if (fn === 'range' && DATE_TYPES.has(prop.type)) {
    // A span of days: the server answers it as a number of days.
    return { kind: 'value', text: new Intl.NumberFormat(locale).format(value), unit: 'days' }
  }
  // The rest are numbers of the column: its format, its decimals, at most two where it has none.
  const config = prop.config as { format?: string | null; precision?: number | null }
  const rounded = config.precision == null ? Math.round(value * 100) / 100 : value
  return { kind: 'value', text: formatNumber(rounded, config, locale) }
}
