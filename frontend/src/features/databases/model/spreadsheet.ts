import type { Schemas } from '@/api/client'
import { isDayString, toIsoInstant } from './dates'
import { parseTsv, toTsv } from './grid'
import type { CellPos, CellRange } from './grid'
import { isEditable } from './types'
import type { DateValue, Property, Row } from './types'
import { cellText, cellValue, formatNumberInput, parseCellText, sameCellValue } from './values'
import type { PasteContext } from './values'

export function readClipboard(
  clipboard: Pick<DataTransfer, 'getData' | 'types'>,
): { data: string[][]; sources: CellSource[] } | null {
  const html = clipboard.getData('text/html')
  if (html) {
    // Parse external HTML in an inert template.
    const template = document.createElement('template')
    template.innerHTML = html
    const table = template.content.querySelector('table')
    if (table?.rows.length) {
      for (const element of table.querySelectorAll('script, style')) element.remove()
      for (const br of table.querySelectorAll('br')) br.replaceWith('\n')
      const data = Array.from(table.rows, (row) =>
        Array.from(row.cells).flatMap((cell) => [
          cell.textContent ?? '',
          ...Array<string>(cell.colSpan - 1).fill(''),
        ]),
      )
      const metadata = table.dataset.synaSources
      if (!metadata) return { data, sources: [] }
      try {
        const sources: unknown = JSON.parse(metadata)
        if (Array.isArray(sources) && sources.length === data.flat().length)
          return { data, sources }
      } catch {
        // Malformed internal clipboard data must not fall back to an unscoped paste.
      }
      return null
    }
  }
  const plain = clipboard.getData('text/plain')
  return plain || clipboard.types.includes('text/plain')
    ? { data: parseTsv(plain), sources: [] }
    : null
}

export function writeClipboard(
  clipboard: Pick<DataTransfer, 'setData'>,
  data: string[][],
  sources?: CellSource[],
) {
  clipboard.setData('text/plain', toTsv(data))
  const table = document.createElement('table')
  if (sources) table.dataset.synaSources = JSON.stringify(sources)
  for (const row of data) {
    const tr = table.insertRow()
    for (const text of row) {
      const td = tr.insertCell()
      td.style.whiteSpace = 'pre-wrap'
      text.split(/\r\n?|\n/).forEach((line, index) => {
        if (index) td.append(document.createElement('br'))
        td.append(line)
      })
    }
  }
  clipboard.setData('text/html', table.outerHTML)
}

/** Copy full precision and absolute dates, even when the cell rounds or shows a relative date. */
export function clipboardCell(prop: Property, value: unknown, ctx: PasteContext): string {
  if (prop.type === 'number' && typeof value === 'number') {
    return formatNumberInput(value, ctx.locale)
  }
  if (prop.type === 'date' && value && typeof (value as DateValue).start === 'string') {
    const { start, end } = value as DateValue
    return end ? `${start} → ${end}` : start
  }
  if (prop.type === 'checkbox') return value === true ? 'TRUE' : 'FALSE'
  return cellText(prop, value, ctx)
}

export type PasteIssue = CellPos & {
  prop: Property
  reason:
    'readOnly' | 'unsupported' | 'invalid' | 'option' | 'conflict' | 'writeFailed' | 'notAttempted'
}

export type CellSource = Schemas['SpreadsheetSource'] & { property_type?: Property['type'] }

export function cellSource(row: Row, prop: Property): CellSource {
  return {
    row_id: row.id,
    property_id: prop.id,
    property_type: prop.type,
    expected_version: row.version,
    expected_value: cellValue(row, prop) ?? null,
    level_rank: row.level_rank,
  }
}

export type PasteCell = CellPos & { prop: Property; value: unknown; sources?: number[] }

export interface CellChange {
  row: Row
  prop: Property
  display: unknown
  sources?: number[]
  minimumLevel?: number
}

export function cellKey(row: Row, prop: Property): string {
  return `${row.id}:${prop.id}`
}

function conflicting<T>(matches: T[], prop: Property, value: (cell: T) => unknown): boolean {
  const first = value(matches[0]!)
  return matches.some((cell) => !sameCellValue(prop, value(cell), first))
}

function parsePasteCell(
  prop: Property,
  text: string,
  ctx: PasteContext,
  source: CellSource | undefined,
  types: ReadonlyMap<string, Property['type']>,
) {
  if (
    prop.type === 'person' &&
    source &&
    (source.property_type ?? types.get(source.property_id)) === 'person'
  ) {
    const ids = source.expected_value ?? []
    return Array.isArray(ids) &&
      ids.length <= 100 &&
      ids.every((id) => typeof id === 'string' && ctx.userName(id) !== undefined)
      ? { value: ids }
      : undefined
  }
  return parseCellText(prop, text, ctx)
}

export function planPaste(
  targets: { row: number; col: number; text: string; source?: number }[],
  rows: Row[],
  props: Property[],
  ctx: PasteContext,
  inputs: CellSource[] = [],
  schema: Property[] = props,
) {
  const types = new Map(schema.map((prop) => [prop.id, prop.type]))
  const issues: PasteIssue[] = []
  const accepted: PasteCell[] = []
  const byCell = new Map<string, PasteCell[]>()
  for (const { row, col, text, source } of targets) {
    const prop = props[col]!
    if (!isEditable(prop)) issues.push({ row, col, prop, reason: 'readOnly' })
    else if (prop.type === 'relation' || prop.type === 'page' || prop.type === 'files')
      issues.push({ row, col, prop, reason: 'unsupported' })
    else {
      const parsed = parsePasteCell(
        prop,
        text,
        ctx,
        source === undefined ? undefined : inputs[source],
        types,
      )
      if (!parsed || parsed.newOptions?.length) {
        issues.push({ row, col, prop, reason: parsed ? 'option' : 'invalid' })
        continue
      }
      const cell = {
        row,
        col,
        prop,
        value: parsed.value,
        sources: source === undefined ? [] : [source],
      }
      const existing = rows[row]
      if (existing) {
        const key = cellKey(existing, prop)
        const matches = byCell.get(key) ?? []
        matches.push(cell)
        byCell.set(key, matches)
      } else {
        accepted.push(cell)
      }
    }
  }
  const newRows = [...new Set(accepted.map((cell) => cell.row))].sort((a, b) => a - b)
  const existingRows = new Set<string>()
  for (const matches of byCell.values()) {
    const first = matches[0]!
    if (conflicting(matches, first.prop, (cell) => cell.value)) {
      for (const { row, col, prop } of matches) issues.push({ row, col, prop, reason: 'conflict' })
    } else {
      accepted.push({ ...first, sources: matches.flatMap((cell) => cell.sources ?? []) })
      existingRows.add(rows[first.row]!.id)
    }
  }
  issues.sort((a, b) => a.row - b.row || a.col - b.col)
  return { accepted, issues, newRows, existingRows: existingRows.size }
}

export function fillRange(source: CellRange, pointer: CellPos): CellRange | null {
  const down = Math.max(0, pointer.row - source.bottom)
  const right = Math.max(0, pointer.col - source.right)
  if (down && down >= right) return { ...source, top: source.bottom + 1, bottom: pointer.row }
  if (right) return { ...source, left: source.right + 1, right: pointer.col }
  return null
}

function stepOf(values: number[]): number | null {
  if (values.length < 2) return null
  const step = values[1]! - values[0]!
  return values.slice(1).every((value, index) => {
    const difference = value - values[index]!
    return Math.abs(difference - step) <= Number.EPSILON * Math.max(1, Math.abs(value)) * 4
  })
    ? step
    : null
}

function seriesOf(prop: Property, values: unknown[]): ((offset: number) => unknown) | null {
  if (prop.type === 'number' && values.every((value) => typeof value === 'number')) {
    const step = stepOf(values)
    if (step === null || step === 0) return null
    return (offset) => Number((values.at(-1)! + step * offset).toPrecision(16))
  }
  if (prop.type !== 'date') return null
  const dates = values as (DateValue | null | undefined)[]
  const first = dates[0]
  if (!first) return null
  const day = isDayString(first.start)
  const duration = first.end ? Date.parse(first.end) - Date.parse(first.start) : null
  if (
    !dates.every(
      (date) =>
        date &&
        isDayString(date.start) === day &&
        (date.end ? Date.parse(date.end) - Date.parse(date.start) : null) === duration,
    )
  )
    return null

  const times = dates.map((date) => Date.parse(date!.start))
  const step = stepOf(times)
  if (step === null || step === 0) return null
  const format = (date: Date) => (day ? date.toISOString().slice(0, 10) : toIsoInstant(date))
  return (offset) => {
    const next = times.at(-1)! + step * offset
    const start = new Date(next)
    const end = duration !== null ? new Date(next + duration) : null
    const supported = (date: Date) => date.getUTCFullYear() >= 1 && date.getUTCFullYear() <= 9999
    if (!supported(start) || (end && !supported(end))) return undefined
    return { start: format(start), end: end ? format(end) : null }
  }
}

export function planFill(
  source: CellRange,
  target: CellRange | null,
  rows: Row[],
  props: Property[],
  copy: boolean,
  ctx: PasteContext,
) {
  const preview = new Map<number, Map<number, CellChange>>()
  const changes: CellChange[] = []
  const conflicts: PasteIssue[] = []
  const byCell = new Map<string, (CellChange & { index: number; col: number; series: boolean })[]>()
  const inputs: CellSource[] = []
  const sourceKeys = new Set<string>()
  let skipped = 0
  let series = false
  if (!target) return { preview, changes, conflicts, skipped, series, inputs }
  const down = target.top > source.bottom
  const first = down ? source.top : source.left
  const last = down ? source.bottom : source.right
  const lanes = down ? source.right - source.left + 1 : source.bottom - source.top + 1
  const length = down ? target.bottom - target.top + 1 : target.right - target.left + 1
  for (let lane = 0; lane < lanes; lane += 1) {
    const sources = Array.from({ length: last - first + 1 }, (_, offset) => {
      const row = rows[down ? first + offset : source.top + lane]!
      const prop = props[down ? source.left + lane : first + offset]!
      sourceKeys.add(cellKey(row, prop))
      const ref = inputs.push(cellSource(row, prop)) - 1
      return { row, prop, ref, value: cellValue(row, prop) }
    })
    const uniformType = sources.every(({ prop }) => prop.type === sources[0]!.prop.type)
    const next =
      !copy && uniformType
        ? seriesOf(
            sources[0]!.prop,
            sources.map(({ value }) => value),
          )
        : null
    const sourceLevel = sources.reduce((level, { row }) => Math.max(level, row.level_rank), 0)
    for (let offset = 0; offset < length; offset += 1) {
      const index = target.top + (down ? offset : lane)
      const col = target.left + (down ? lane : offset)
      const row = rows[index]!
      const prop = props[col]!
      const from = sources[offset % sources.length]!
      const extrapolate = next && from.prop.type === prop.type
      // A fill is derived from the source cells and cannot lower their clearance.
      if (
        !isEditable(prop) ||
        !isEditable(from.prop) ||
        row.level_rank < (extrapolate ? sourceLevel : from.row.level_rank)
      ) {
        skipped += 1
        continue
      }
      // Keep references in their own property so the server can scope their display per reader.
      if (
        from.prop.id !== prop.id &&
        (from.prop.type === 'relation' ||
          from.prop.type === 'page' ||
          from.prop.type === 'files' ||
          prop.type === 'relation' ||
          prop.type === 'page' ||
          prop.type === 'files')
      ) {
        skipped += 1
        continue
      }
      let display: unknown
      if (extrapolate) {
        display = next(offset + 1)
        if (display === undefined || (typeof display === 'number' && Math.abs(display) > 1e15)) {
          skipped += 1
          continue
        }
      } else if (
        from.prop.id === prop.id ||
        (from.prop.type === prop.type && !['select', 'status', 'multi_select'].includes(prop.type))
      ) {
        display = from.value ?? null
      } else {
        const parsed = parseCellText(prop, clipboardCell(from.prop, from.value, ctx), ctx)
        if (!parsed || parsed.newOptions?.length) {
          skipped += 1
          continue
        }
        display = parsed.value
      }
      const key = cellKey(row, prop)
      const matches = byCell.get(key) ?? []
      matches.push({
        row,
        prop,
        display,
        index,
        col,
        sources: extrapolate ? sources.map((item) => item.ref) : [from.ref],
        series: Boolean(extrapolate),
      })
      byCell.set(key, matches)
    }
  }
  for (const matches of byCell.values()) {
    const { row, prop, display } = matches[0]!
    if (sourceKeys.has(cellKey(row, prop)) || conflicting(matches, prop, (cell) => cell.display)) {
      for (const { index, col } of matches) {
        conflicts.push({ row: index, col, prop, reason: 'conflict' })
      }
      continue
    }
    const change = {
      row,
      prop,
      display,
      sources: [...new Set(matches.flatMap((match) => match.sources ?? []))],
    }
    changes.push(change)
    for (const match of matches) {
      const cells = preview.get(match.index) ?? new Map()
      cells.set(match.col, change)
      preview.set(match.index, cells)
      series ||= match.series
    }
  }
  conflicts.sort((a, b) => a.row - b.row || a.col - b.col)
  return { preview, changes, conflicts, skipped: skipped + conflicts.length, series, inputs }
}
