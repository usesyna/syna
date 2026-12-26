import { expect, it } from 'vitest'
import { dayRange, pageConditions, withPageFilter } from './pageFilter'
import type { PageFilter } from './pageFilter'
import type { Property, PropertyType, ViewConfig } from './types'
import type { QuerySpec } from './viewState'

const prop = (id: string, type: PropertyType) => ({ id, name: id, type, config: {} }) as Property
const config = (patch: Partial<ViewConfig> = {}) => ({ filter: null, ...patch }) as ViewConfig
const ask = (filter: Partial<PageFilter>, properties: Property[], patch = {}, layout = 'table') =>
  pageConditions(
    { dates: '', person: '', ...filter },
    properties,
    { layout } as never,
    config(patch),
  )

const columns = [
  prop('made', 'created_time'),
  prop('start', 'date'),
  prop('due', 'date'),
  prop('by', 'created_by'),
  prop('owner', 'person'),
]

it('filters the first date and person of a database', () => {
  expect(ask({ dates: 'this_month', person: 'me' }, columns).leaves).toEqual([
    { property: 'start', operator: 'is_within', value: 'this_month' },
    { property: 'owner', operator: 'contains', value: 'me' },
  ])
})

it('follows the date a chart or a calendar is about', () => {
  const chart = { chart: { axis: 'due' } }
  expect(ask({ dates: 'past_30_days' }, columns, chart, 'chart').on).toEqual([columns[2]])
  expect(ask({ dates: 'last_week' }, columns, { date_property: 'due' }, 'calendar').on).toEqual([
    columns[2],
  ])
})

it('falls back to who added the row and when, and leaves other databases alone', () => {
  const plain = [prop('made', 'created_time'), prop('by', 'created_by')]
  expect(ask({ dates: '2026-01-01..2026-01-31', person: 'u' }, plain).leaves).toEqual([
    { property: 'made', operator: 'between', value: ['2026-01-01', '2026-01-31'] },
    { property: 'by', operator: 'equals', value: 'u' },
  ])
  expect(ask({ dates: 'this_month', person: 'me' }, [prop('t', 'title')]).leaves).toEqual([])
  expect(ask({ dates: 'whenever' }, columns).leaves).toEqual([])
  expect(dayRange('this_month')).toBeNull()
})

it('narrows the filter of the view and never one that waits for repair', () => {
  const leaf = { property: 'owner', operator: 'contains', value: 'me' }
  const own = { or: [{ property: 'due', operator: 'is_empty' }] }
  const spec = { filter: own, sorts: [] } as unknown as QuerySpec
  expect(withPageFilter(spec, [leaf]).filter).toEqual({ and: [own, leaf] })
  expect(withPageFilter(spec, [])).toBe(spec)
  const suspended = { filter_suspended: true, sorts: [] } as unknown as QuerySpec
  expect(withPageFilter(suspended, [leaf])).toBe(suspended)
})
