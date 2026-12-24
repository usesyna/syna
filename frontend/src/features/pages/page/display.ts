import { useTranslation } from 'react-i18next'
import type { Schemas } from '@/api/client'

export type RowPageLayout = Schemas['RowPageLayout']
export const rowPageLayouts = ['stacked', 'panel', 'tabs'] as const satisfies RowPageLayout[]

export const pageDisplayFields = [
  'full_width',
  'show_subpages',
  'show_backlinks',
  'page_layout',
] as const
export type PageDisplayField = (typeof pageDisplayFields)[number]
export type DisplayValue = boolean | RowPageLayout

/** How a menu or a set of buttons names a choice; `inherit` is having none. */
export function displayChoice(value: DisplayValue | null): string {
  return value === null ? 'inherit' : String(value)
}

export function displayFromChoice(field: PageDisplayField, choice: string): DisplayValue | null {
  if (choice === 'inherit') return null
  return field === 'page_layout' ? (choice as RowPageLayout) : choice === 'true'
}

export function displayOptions(field: PageDisplayField): readonly DisplayValue[] {
  if (field === 'page_layout') return rowPageLayouts
  const first = field !== 'full_width'
  return [first, !first]
}

/** The name of a value of a field, such as "Wide". */
export function useDisplayName() {
  const { t } = useTranslation('pages')
  return (field: PageDisplayField, value: DisplayValue) =>
    field === 'page_layout'
      ? t(`display.page_layout.${value as RowPageLayout}`)
      : t(`display.${field}.${value ? 'true' : 'false'}`)
}
