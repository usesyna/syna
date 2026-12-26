/*
 * The one filter of a dashboard: dates and a person, added to what every database view in the
 * page asks, on the property of its database that fits. It narrows what a view shows and never
 * becomes part of the view.
 */
import { daySpan, PERIODS, toApiFilter } from './filters'
import type { FilterLeaf, FilterNode, Property, PropertyType, View, ViewConfig } from './types'
import type { QuerySpec } from './viewState'

export interface PageFilter {
  /** A period as the filters of a view name it, or two days: `2026-01-01..2026-01-31`. */
  dates: string
  /** A user id, or `me`. */
  person: string
}

const DAYS = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/

/** The first and last day of a range written in the filter. */
export function dayRange(dates: string): [string, string] | null {
  const match = DAYS.exec(dates)
  return match ? [match[1]!, match[2]!] : null
}

export function isEmptyPageFilter(filter: PageFilter | null | undefined): boolean {
  return !filter || (!filter.dates && !filter.person)
}

// The dates of a view can be those of the row itself.
const DATED = new Set<PropertyType>(['date', 'created_time', 'last_edited_time'])

/** The date a view is about: that of its chart or calendar, else the first of the database. */
export function dateFor(properties: Property[], view: Pick<View, 'layout'>, config: ViewConfig) {
  const dated = (id: string | null | undefined) =>
    id ? properties.find((prop) => prop.id === id && DATED.has(prop.type)) : undefined
  return (
    (view.layout === 'chart' ? dated(config.chart?.axis) : undefined) ??
    (view.layout === 'calendar' || view.layout === 'timeline'
      ? dated(config.date_property)
      : undefined) ??
    properties.find((prop) => prop.type === 'date') ??
    properties.find((prop) => prop.type === 'created_time')
  )
}

export function personFor(properties: Property[]) {
  return (
    properties.find((prop) => prop.type === 'person') ??
    properties.find((prop) => prop.type === 'created_by')
  )
}

/** The conditions the filter of the page adds to a view, and the properties they are on. */
export function pageConditions(
  filter: PageFilter | null | undefined,
  properties: Property[],
  view: Pick<View, 'layout'>,
  config: ViewConfig,
): { leaves: FilterLeaf[]; on: Property[] } {
  const leaves: FilterLeaf[] = []
  const on: Property[] = []
  const date = filter?.dates ? dateFor(properties, view, config) : undefined
  if (filter && date) {
    const days = dayRange(filter.dates)
    const known = days ?? (PERIODS as readonly string[]).includes(filter.dates)
    if (known || daySpan(filter.dates)) {
      leaves.push({
        property: date.id,
        operator: days ? 'between' : 'is_within',
        value: days ?? filter.dates,
      })
      on.push(date)
    }
  }
  const person = filter?.person ? personFor(properties) : undefined
  if (filter && person) {
    leaves.push({
      property: person.id,
      operator: person.type === 'person' ? 'contains' : 'equals',
      value: filter.person,
    })
    on.push(person)
  }
  return { leaves, on }
}

export function withPageFilter(spec: QuerySpec, leaves: FilterLeaf[]): QuerySpec {
  if (!leaves.length || spec.filter_suspended) return spec
  const own = (spec.filter ?? null) as FilterNode | null
  return { ...spec, filter: toApiFilter({ and: [...(own ? [own] : []), ...leaves] }) }
}
