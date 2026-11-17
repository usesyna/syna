import { CalendarDays, ChartGantt, Kanban, LayoutGrid, List, Table2 } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Database, Layout, Property, ViewConfig } from '../model/types'
import { DATE_TYPES, GROUPABLE_TYPES } from '../model/types'

export const LAYOUTS: Layout[] = ['table', 'board', 'list', 'gallery', 'calendar', 'timeline']

export const LAYOUT_ICONS: Record<Layout, LucideIcon> = {
  table: Table2,
  board: Kanban,
  list: List,
  gallery: LayoutGrid,
  calendar: CalendarDays,
  timeline: ChartGantt,
}

/** The property a board groups by when nothing is chosen: a status, else a select, else a person. */
export function boardProperty(properties: Property[]): Property | undefined {
  return (
    properties.find((prop) => prop.type === 'status') ??
    properties.find((prop) => prop.type === 'select') ??
    properties.find((prop) => GROUPABLE_TYPES.has(prop.type))
  )
}

export function dateProperty(properties: Property[]): Property | undefined {
  return (
    properties.find((prop) => prop.type === 'date') ??
    properties.find((prop) => DATE_TYPES.has(prop.type))
  )
}

/** Sensible settings for a new view of a layout. */
export function initialConfig(layout: Layout, database: Database): Partial<ViewConfig> {
  if (layout === 'board') {
    const prop = boardProperty(database.properties)
    return prop ? { group_by: prop.id } : {}
  }
  if (layout === 'calendar' || layout === 'timeline') {
    const prop = dateProperty(database.properties)
    return prop ? { date_property: prop.id } : {}
  }
  if (layout === 'gallery') {
    const files = database.properties.find((prop) => prop.type === 'files')
    return { cover: files?.id ?? null }
  }
  return {}
}
