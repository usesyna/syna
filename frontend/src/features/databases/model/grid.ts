/*
 * The keyboard model of the table: a cursor on one cell, an optional range
 * anchored where Shift was first held, and what each key does with them.
 */

export interface CellPos {
  row: number
  col: number
}

export interface GridSize {
  rows: number
  cols: number
}

export interface GridKey {
  key: string
  shift?: boolean
  /** Cmd on Apple devices, Ctrl elsewhere. */
  mod?: boolean
  alt?: boolean
}

export type GridAction =
  | { kind: 'move'; to: CellPos; extend: boolean }
  | { kind: 'edit'; initial?: string }
  | { kind: 'toggle' }
  | { kind: 'clear' }
  | { kind: 'open' }
  | { kind: 'addRow' }
  | { kind: 'selectAll' }
  | { kind: 'selectRow' }
  | { kind: 'undo' }
  | { kind: 'redo' }
  | { kind: 'exit' }
  | { kind: 'none' }

export function clamp(pos: CellPos, size: GridSize): CellPos {
  return {
    row: Math.max(0, Math.min(size.rows - 1, pos.row)),
    col: Math.max(0, Math.min(size.cols - 1, pos.col)),
  }
}

/** Whether a key types a character, so that it starts editing the cell with it. */
export function isPrintable(event: GridKey): boolean {
  return event.key.length === 1 && !event.mod && !event.alt
}

/**
 * What a key does while the cursor is on a cell and nothing is being edited.
 * `page` is the number of rows a Page Up or Page Down jumps.
 */
export function keyAction(
  event: GridKey,
  cursor: CellPos,
  size: GridSize,
  options: { page: number; checkbox: boolean; editable: boolean },
): GridAction {
  const { key, shift = false, mod = false } = event
  const move = (to: CellPos, extend = shift): GridAction => ({
    kind: 'move',
    to: clamp(to, size),
    extend,
  })
  switch (key) {
    case 'ArrowUp':
      return move({ row: mod ? 0 : cursor.row - 1, col: cursor.col })
    case 'ArrowDown':
      return move({ row: mod ? size.rows - 1 : cursor.row + 1, col: cursor.col })
    case 'ArrowLeft':
      return move({ row: cursor.row, col: mod ? 0 : cursor.col - 1 })
    case 'ArrowRight':
      return move({ row: cursor.row, col: mod ? size.cols - 1 : cursor.col + 1 })
    case 'Home':
      return move({ row: mod ? 0 : cursor.row, col: 0 })
    case 'End':
      return move({ row: mod ? size.rows - 1 : cursor.row, col: size.cols - 1 })
    case 'PageUp':
      return move({ row: cursor.row - options.page, col: cursor.col })
    case 'PageDown':
      return move({ row: cursor.row + options.page, col: cursor.col })
    case 'Tab': {
      const step = shift ? -1 : 1
      let col = cursor.col + step
      let row = cursor.row
      if (col >= size.cols) {
        if (row >= size.rows - 1) return { kind: 'none' }
        col = 0
        row += 1
      } else if (col < 0) {
        if (row === 0) return { kind: 'none' }
        col = size.cols - 1
        row -= 1
      }
      return move({ row, col }, false)
    }
    case 'Enter':
      if (mod) return options.editable ? { kind: 'addRow' } : { kind: 'none' }
      if (shift) return { kind: 'open' }
      if (!options.editable) return { kind: 'open' }
      return options.checkbox ? { kind: 'toggle' } : { kind: 'edit' }
    case 'F2':
      return options.editable && !options.checkbox ? { kind: 'edit' } : { kind: 'none' }
    case ' ':
      if (shift) return { kind: 'selectRow' }
      if (options.checkbox && options.editable) return { kind: 'toggle' }
      if (!options.editable) return { kind: 'open' }
      return { kind: 'edit', initial: ' ' }
    case 'Backspace':
    case 'Delete':
      return options.editable ? { kind: 'clear' } : { kind: 'none' }
    case 'Escape':
      return { kind: 'exit' }
    case 'a':
    case 'A':
      if (mod) return { kind: 'selectAll' }
      break
    case 'z':
    case 'Z':
      if (mod) {
        if (!options.editable) return { kind: 'none' }
        return { kind: shift ? 'redo' : 'undo' }
      }
      break
    case 'y':
    case 'Y':
      if (mod && !shift) return options.editable ? { kind: 'redo' } : { kind: 'none' }
      break
    default:
      break
  }
  if (options.editable && !options.checkbox && isPrintable(event)) {
    return { kind: 'edit', initial: key }
  }
  return { kind: 'none' }
}

export interface CellRange {
  top: number
  left: number
  bottom: number
  right: number
}

/** The rectangle between the anchor of a selection and the cursor. */
export function rangeOf(anchor: CellPos, cursor: CellPos): CellRange {
  return {
    top: Math.min(anchor.row, cursor.row),
    bottom: Math.max(anchor.row, cursor.row),
    left: Math.min(anchor.col, cursor.col),
    right: Math.max(anchor.col, cursor.col),
  }
}

export function inRange(range: CellRange | null, row: number, col: number): boolean {
  return (
    range !== null &&
    row >= range.top &&
    row <= range.bottom &&
    col >= range.left &&
    col <= range.right
  )
}

/** Cells as tab-separated text, the format spreadsheets copy and paste. */
export function toTsv(cells: string[][]): string {
  const quote = (text: string) => (/[\t\n"]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text)
  return cells.map((row) => row.map(quote).join('\t')).join('\n')
}

/** Reads tab-separated text, with the quoting spreadsheets use for tabs and line breaks. */
export function parseTsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  const input = text.replace(/\r\n?/g, '\n').replace(/\n$/, '')
  for (let index = 0; index < input.length; index += 1) {
    const char = input[index]!
    if (quoted) {
      if (char === '"' && input[index + 1] === '"') {
        cell += '"'
        index += 1
      } else if (char === '"') {
        quoted = false
      } else {
        cell += char
      }
    } else if (char === '"' && cell === '') {
      quoted = true
    } else if (char === '\t') {
      row.push(cell)
      cell = ''
    } else if (char === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
    } else {
      cell += char
    }
  }
  row.push(cell)
  rows.push(row)
  return rows
}

/**
 * Where pasted cells land: from the cursor, or tiled over a larger selection
 * when one cell is pasted onto many (as spreadsheets do).
 */
export function pasteTargets(
  data: string[][],
  cursor: CellPos,
  range: CellRange | null,
  size: GridSize,
): { row: number; col: number; text: string }[] {
  const targets: { row: number; col: number; text: string }[] = []
  const single = data.length === 1 && data[0]!.length === 1
  if (single && range && (range.bottom > range.top || range.right > range.left)) {
    for (let row = range.top; row <= range.bottom; row += 1) {
      for (let col = range.left; col <= range.right; col += 1) {
        targets.push({ row, col, text: data[0]![0]! })
      }
    }
    return targets
  }
  const origin = range ? { row: range.top, col: range.left } : cursor
  data.forEach((cells, rowOffset) =>
    cells.forEach((text, colOffset) => {
      const row = origin.row + rowOffset
      const col = origin.col + colOffset
      if (row < size.rows && col < size.cols) targets.push({ row, col, text })
    }),
  )
  return targets
}
