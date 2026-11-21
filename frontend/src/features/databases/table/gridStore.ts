import { useSyncExternalStore } from 'react'
import { rangeOf } from '../model/grid'
import type { CellPos, CellRange } from '../model/grid'
import type { planFill } from '../model/spreadsheet'

export type FillPreview = ReturnType<typeof planFill> & { x: number; y: number; copy: boolean }

export interface GridState {
  cursor: CellPos | null
  /** Where Shift was first held: the other corner of the selected range. */
  anchor: CellPos | null
  editing: { row: number; col: number; initial?: string } | null
  fill: FillPreview | null
  copied: CellRange | null
}

/**
 * The cursor, range and editing state of a table, outside React state: a
 * row re-renders only when what it shows of them changes, so moving through
 * ten thousand rows touches two of them.
 */
export class GridStore {
  private state: GridState = { cursor: null, anchor: null, editing: null, fill: null, copied: null }
  private listeners = new Set<() => void>()

  get = (): GridState => this.state

  set(next: Partial<GridState>): void {
    this.state = { ...this.state, ...next }
    for (const listener of this.listeners) listener()
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  selection(): CellRange | null {
    const { cursor, anchor } = this.state
    return cursor ? rangeOf(anchor ?? cursor, cursor) : null
  }

  range(): CellRange | null {
    const { cursor, anchor } = this.state
    if (!cursor || !anchor) return null
    if (cursor.row === anchor.row && cursor.col === anchor.col) return null
    return rangeOf(anchor, cursor)
  }
}

/**
 * What one row shows of the grid state, as a string so that equal states
 * compare equal: the cursor column, the selected columns, the edited column.
 */
export function rowSlice(store: GridStore, row: number): string {
  const { cursor, editing, copied } = store.get()
  const range = store.range()
  const parts: string[] = []
  if (cursor?.row === row) parts.push(`c${cursor.col}`)
  if (range && row >= range.top && row <= range.bottom) parts.push(`r${range.left}-${range.right}`)
  if (copied && row >= copied.top && row <= copied.bottom)
    parts.push(`k${copied.top}-${copied.bottom}-${copied.left}-${copied.right}`)
  const selection = store.selection()
  if (!editing && selection?.bottom === row) parts.push(`h${selection.right}`)
  if (editing?.row === row)
    parts.push(`e${editing.col}:${encodeURIComponent(editing.initial ?? '')}`)
  return parts.join('|')
}

export function parseSlice(slice: string): {
  cursor: number | null
  range: [number, number] | null
  editing: number | null
  handle: number | null
  copied: CellRange | null
  initial: string | undefined
} {
  let cursor: number | null = null
  let range: [number, number] | null = null
  let editing: number | null = null
  let handle: number | null = null
  let copied: CellRange | null = null
  let initial: string | undefined
  for (const part of slice ? slice.split('|') : []) {
    if (part.startsWith('c')) cursor = Number(part.slice(1))
    else if (part.startsWith('h')) handle = Number(part.slice(1))
    else if (part.startsWith('k')) {
      const [top, bottom, left, right] = part.slice(1).split('-').map(Number)
      copied = { top: top!, bottom: bottom!, left: left!, right: right! }
    } else if (part.startsWith('r')) {
      const [left, right] = part.slice(1).split('-').map(Number)
      range = [left!, right!]
    } else if (part.startsWith('e')) {
      const separator = part.indexOf(':')
      editing = Number(part.slice(1, separator))
      initial = decodeURIComponent(part.slice(separator + 1)) || undefined
    }
  }
  return { cursor, range, editing, handle, copied, initial }
}

export function useRowSlice(store: GridStore, row: number): string {
  return useSyncExternalStore(store.subscribe, () => rowSlice(store, row))
}

export function useGridState<T>(store: GridStore, select: (state: GridState) => T): T {
  return useSyncExternalStore(store.subscribe, () => select(store.get()))
}
