import type { PropertyType } from './types'

const DEFAULT_WIDTHS: Record<PropertyType, number> = {
  title: 280,
  button: 150,
  text: 240,
  number: 120,
  checkbox: 100,
  date: 180,
  select: 160,
  status: 150,
  multi_select: 220,
  person: 180,
  url: 200,
  email: 210,
  phone: 150,
  place: 220,
  files: 200,
  relation: 220,
  page: 220,
  mention: 300,
  sub_pages: 280,
  pull_requests: 240,
  rollup: 150,
  formula: 170,
  created_time: 180,
  last_edited_time: 180,
  created_by: 170,
  last_edited_by: 170,
  unique_id: 100,
}

export function defaultColumnWidth(type: PropertyType): number {
  return DEFAULT_WIDTHS[type] ?? 180
}

export const BOARD_COLUMN_WIDTHS = { small: 232, medium: 272, large: 320 } as const
