import {
  BarChart3,
  CalendarDays,
  ChartGantt,
  ClipboardList,
  Kanban,
  LayoutGrid,
  List,
  Map,
  Newspaper,
  Table2,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Database, Layout, Property, ViewConfig } from '../model/types'
import {
  CHART_DIMENSIONS,
  DATE_TYPES,
  DEFAULT_CHART,
  GROUPABLE_TYPES,
  PAGE_COVER,
} from '../model/types'

export const LAYOUTS: Layout[] = [
  'table',
  'board',
  'list',
  'gallery',
  'feed',
  'calendar',
  'timeline',
  'map',
  'chart',
  'form',
]

export const LAYOUT_ICONS: Record<Layout, LucideIcon> = {
  table: Table2,
  board: Kanban,
  list: List,
  gallery: LayoutGrid,
  feed: Newspaper,
  calendar: CalendarDays,
  timeline: ChartGantt,
  map: Map,
  chart: BarChart3,
  form: ClipboardList,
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

/** A few properties that read well on a card: people, options and a date. */
function cardProperties(properties: Property[], except: string | null): string[] {
  const preferred = ['person', 'select', 'multi_select', 'status', 'date']
  return properties
    .filter((prop) => prop.id !== except && preferred.includes(prop.type))
    .sort((a, b) => preferred.indexOf(a.type) - preferred.indexOf(b.type))
    .slice(0, 3)
    .map((prop) => prop.id)
}

/** Sensible settings for a new view of a layout. */
export function initialConfig(layout: Layout, database: Database): Partial<ViewConfig> {
  if (layout === 'chart') {
    const axis = database.properties.find((prop) => CHART_DIMENSIONS.has(prop.type))
    return { chart: { ...DEFAULT_CHART, axis: axis?.id ?? null } }
  }
  if (layout === 'board') {
    const prop = boardProperty(database.properties)
    return prop
      ? { group_by: prop.id, visible_properties: cardProperties(database.properties, prop.id) }
      : {}
  }
  if (layout === 'calendar' || layout === 'timeline') {
    const prop = dateProperty(database.properties)
    return prop ? { date_property: prop.id } : {}
  }
  if (layout === 'map') {
    const place = database.properties.find((prop) => prop.type === 'place')
    return {
      place_property: place?.id ?? null,
      visible_properties: cardProperties(database.properties, null),
    }
  }
  if (layout === 'gallery') {
    const files = database.properties.find((prop) => prop.type === 'files')
    return {
      cover: files?.id ?? PAGE_COVER,
      visible_properties: cardProperties(database.properties, null),
    }
  }
  if (layout === 'list' || layout === 'feed') {
    return { visible_properties: cardProperties(database.properties, null) }
  }
  return {}
}
