import type { LinkedCell, LinkedProperty, LinkedRow } from './api'

/** The option a cell holds, or those of a multiple choice. */
export function optionsOf(property: LinkedProperty, cell: LinkedCell | undefined) {
  const chosen = cell?.names ?? (cell?.text ? [cell.text] : [])
  return property.options.filter((option) => chosen.includes(option.id))
}

export const isChoice = (property: LinkedProperty) =>
  ['select', 'status', 'multi_select'].includes(property.type)

export const isPerson = (property: LinkedProperty) =>
  ['person', 'created_by', 'last_edited_by'].includes(property.type)

/** The names of the people a cell holds; one that server does not name is left out. */
export function peopleOf(property: LinkedProperty, row: LinkedRow): string[] {
  const cell = row.cells[property.id]
  const ids = cell?.names ?? (cell?.text ? [cell.text] : [])
  return ids.flatMap((id) => row.people[id] ?? [])
}

/** What a field holds while it is edited: text, or whether it is ticked. */
export type Draft = string | boolean

export function draftOf(property: LinkedProperty, row: LinkedRow): Draft {
  if (property.type === 'title') return row.title
  const cell = row.cells[property.id]
  if (property.type === 'checkbox') return cell?.checked ?? false
  if (property.type === 'number') return cell?.number == null ? '' : String(cell.number)
  if (property.type === 'date') return cell?.start ?? ''
  return cell?.text ?? ''
}

/** A date with a time or an end is more than the field here holds: it is changed there. */
export function editableHere(property: LinkedProperty, row: LinkedRow): boolean {
  if (!property.editable) return false
  if (property.type !== 'date') return true
  const cell = row.cells[property.id]
  return !cell?.end && (!cell?.start || /^\d{4}-\d{2}-\d{2}$/.test(cell.start))
}

/** The value to send for what was typed; undefined when it is not one. */
export function valueOf(property: LinkedProperty, draft: Draft) {
  if (typeof draft === 'boolean') return draft
  const text = draft.trim()
  if (property.type === 'number') {
    if (!text) return null
    const number = Number(text.replace(',', '.'))
    return Number.isFinite(number) ? number : undefined
  }
  if (!text) return null
  return property.type === 'date' ? { start: text, end: null } : text
}

/** Only what the person changed: the rest of the row is not sent back. */
export function changesOf(
  properties: LinkedProperty[],
  row: LinkedRow,
  drafts: Record<string, Draft>,
): { title?: string; values: Record<string, never> } | { wrong: string } {
  const values: Record<string, unknown> = {}
  let title: string | undefined
  for (const property of properties) {
    const draft = drafts[property.id]
    if (draft === undefined || draft === draftOf(property, row)) continue
    if (property.type === 'title') {
      title = String(draft).trim()
      continue
    }
    const value = valueOf(property, draft)
    if (value === undefined) return { wrong: property.id }
    values[property.id] = value
  }
  return { ...(title === undefined ? {} : { title }), values: values as Record<string, never> }
}
