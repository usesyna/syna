export const pageDisplayFields = ['full_width', 'show_subpages', 'show_backlinks'] as const
export type PageDisplayField = (typeof pageDisplayFields)[number]

export function displayValue(value: boolean): 'true' | 'false' {
  return value ? 'true' : 'false'
}

export function displayChoice(value: boolean | null): 'true' | 'false' | 'inherit' {
  return value === null ? 'inherit' : displayValue(value)
}

export function displayOptions(field: PageDisplayField): [boolean, boolean] {
  const first = field !== 'full_width'
  return [first, !first]
}
