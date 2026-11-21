import { describe, expect, it } from 'vitest'
import { personNameLookup } from './values'
import {
  cellSource,
  fillRange,
  planFill,
  planPaste,
  readClipboard,
  writeClipboard,
} from './spreadsheet'
import type { Property, PropertyType, Row } from './types'

const prop = (id: string, type: PropertyType) => ({ id, name: id, type, config: {} }) as Property
let rowNumber = 0
const row = (values: Record<string, unknown>, level_rank = 10) =>
  ({ id: String(++rowNumber), values, level_rank }) as Row
const ctx = { locale: 'en-US', userName: () => undefined, userIdByName: () => undefined }

describe('spreadsheet clipboard', () => {
  it('round-trips tabs, lines, quotes and markup through both formats', () => {
    const data = [
      ['a\tb', 'line 1\nline 2', '<img src="ignored">'],
      ['', 'TRUE', ''],
    ]
    const formats = new Map<string, string>()
    writeClipboard({ setData: (type, text) => void formats.set(type, text) }, data)
    const clipboard = {
      getData: (type: string) => formats.get(type) ?? '',
      types: [...formats.keys()],
    }
    expect(formats.get('text/html')).toContain('&lt;img')
    expect(readClipboard(clipboard)?.data).toEqual(data)
    formats.delete('text/html')
    expect(readClipboard(clipboard)?.data).toEqual(data)
  })

  it('carries source versions and clearance through an internal clipboard round trip', () => {
    const formats = new Map<string, string>()
    const sources = [
      {
        row_id: 'row',
        property_id: 'notes',
        expected_value: 'text',
        expected_version: 3,
        level_rank: 20,
      },
    ]
    writeClipboard({ setData: (type, value) => void formats.set(type, value) }, [['text']], sources)
    expect(
      readClipboard({ getData: (type) => formats.get(type) ?? '', types: [...formats.keys()] }),
    ).toEqual({ data: [['text']], sources })
  })

  it('preserves validated person IDs across columns and rejects ambiguous pasted names', () => {
    const people = new Map([
      ['a', 'Sam'],
      ['b', 'SAM'],
      ['c', 'Ren'],
    ])
    const context = {
      ...ctx,
      userName: (id: string) => people.get(id),
      userIdByName: personNameLookup(people),
    }
    const person = prop('assignee', 'person')
    const inputs = ['a', 'b', 'missing'].map((id) => cellSource(row({ assignee: [id] }), person))
    const targets = inputs.map((_, index) => ({ row: index, col: 0, text: 'Sam', source: index }))
    const props = [prop('reviewer', 'person')]
    const plan = planPaste(targets, [], props, context, inputs)
    expect(plan.accepted.map(({ value, sources }) => [value, sources])).toEqual([
      [['a'], [0]],
      [['b'], [1]],
    ])
    expect(plan.issues).toMatchObject([{ row: 2, reason: 'invalid' }])
    const plain = planPaste(
      [
        { row: 0, col: 0, text: ' Sam ' },
        { row: 1, col: 0, text: 'ren' },
      ],
      [],
      props,
      context,
    )
    expect(plain.accepted.map(({ value }) => value)).toEqual([['c']])
    expect(plain.issues).toMatchObject([{ row: 0, reason: 'invalid' }])
  })

  it('reads external table rows, keeping blank columns and ignoring embedded markup', () => {
    const html =
      '<table><tr><td colspan="2">North<br>East</td><td>42<script>ignored</script></td></tr></table>'
    expect(readClipboard({ getData: () => html, types: ['text/html'] })?.data).toEqual([
      ['North\nEast', '', '42'],
    ])
  })

  it('keeps invalid values, unknown options and read-only cells out of paste writes', () => {
    const props = [
      prop('Points', 'number'),
      prop('Done', 'checkbox'),
      prop('Date', 'date'),
      prop('Label', 'select'),
      prop('Computed', 'unique_id'),
      prop('Attachment', 'files'),
    ]
    const values = ['10', 'maybe', '2026-02-30', 'new option', '5', 'receipt.pdf']
    const plan = planPaste(
      values.map((text, col) => ({ row: 9, col, text })),
      [],
      props,
      ctx,
    )
    expect(plan.accepted.map(({ value }) => value)).toEqual([10])
    expect(plan.issues.map(({ row, reason }) => [row, reason])).toEqual([
      [9, 'invalid'],
      [9, 'invalid'],
      [9, 'option'],
      [9, 'readOnly'],
      [9, 'unsupported'],
    ])
  })

  it('rejects conflicting values for the same grouped cell and coalesces equal values', () => {
    const shared = { ...row({}), id: 'shared' }
    const rows = [shared, { ...shared }]
    const props = [prop('notes', 'text'), prop('points', 'number')]
    const plan = planPaste(
      [
        { row: 0, col: 0, text: 'first' },
        { row: 0, col: 1, text: '3' },
        { row: 1, col: 0, text: 'second' },
        { row: 1, col: 1, text: '3.0' },
      ],
      rows,
      props,
      ctx,
    )
    expect(plan.accepted.map(({ row, col, value }) => [row, col, value])).toEqual([[0, 1, 3]])
    expect(plan.issues.map(({ row, col, reason }) => [row, col, reason])).toEqual([
      [0, 0, 'conflict'],
      [1, 0, 'conflict'],
    ])
    expect(plan.existingRows).toBe(1)
  })

  it('plans new rows only for lines with at least one accepted cell', () => {
    const props = [prop('ID', 'unique_id'), prop('Points', 'number')]
    const targets = [
      { row: 1, col: 0, text: '1' },
      { row: 2, col: 0, text: '2' },
      { row: 3, col: 0, text: '3' },
    ]
    expect(planPaste(targets, [row({})], props, ctx).newRows).toEqual([])
    expect(
      planPaste([...targets, { row: 2, col: 1, text: '2' }], [row({})], props, ctx).newRows,
    ).toEqual([2])
  })
})

describe('fill handle', () => {
  const source = { top: 0, bottom: 1, left: 0, right: 1 }
  const props = [prop('points', 'number'), prop('when', 'date')]
  const day = (start: string) => ({ start, end: null })
  const rows = [
    row({ points: 1, when: day('2026-10-24') }),
    row({ points: 2, when: day('2026-10-25') }),
    row({}),
    row({}),
  ]
  const range = fillRange(source, { row: 3, col: 1 })

  it('continues numeric and calendar series, and Alt repeats the source block', () => {
    const result = planFill(source, range, rows, props, false, ctx)
    expect(result.series).toBe(true)
    expect(result.preview.get(2)?.get(0)?.display).toBe(3)
    expect(result.preview.get(3)?.get(1)?.display).toEqual(day('2026-10-27'))

    const copy = planFill(source, range, rows, props, true, ctx)
    expect(copy.series).toBe(false)
    expect(copy.preview.get(2)?.get(0)?.display).toBe(1)
    expect(copy.preview.get(3)?.get(1)?.display).toEqual(day('2026-10-25'))
  })

  it('preserves the duration and time of a date range when continuing its series', () => {
    const source = { top: 0, bottom: 1, left: 0, right: 0 }
    const rows = [
      row({ when: { start: '2026-10-24T09:00:00Z', end: '2026-10-24T10:00:00Z' } }),
      row({ when: { start: '2026-10-25T09:00:00Z', end: '2026-10-25T10:00:00Z' } }),
      row({}),
    ]
    const result = planFill(
      source,
      fillRange(source, { row: 2, col: 0 }),
      rows,
      [props[1]!],
      false,
      ctx,
    )
    expect(result.preview.get(2)?.get(0)?.display).toEqual({
      start: '2026-10-26T09:00:00Z',
      end: '2026-10-26T10:00:00Z',
    })
  })

  it('omits conflicts from both fill preview and writes, and writes equal targets once', () => {
    const shared = row({})
    const grouped = [
      row({ points: 1, when: day('2026-10-24') }),
      row({ points: 3, when: day('2026-10-24') }),
      shared,
      { ...shared },
    ]
    const result = planFill(source, range, grouped, props, false, ctx)
    expect(result.preview.get(2)?.has(0)).toBe(false)
    expect(result.preview.get(3)?.has(0)).toBe(false)
    expect(result.preview.get(2)?.get(1)?.display).toEqual(day('2026-10-24'))
    expect(result.preview.get(3)?.get(1)?.display).toEqual(day('2026-10-24'))
    expect(result.changes).toMatchObject([
      { row: shared, prop: props[1], display: day('2026-10-24') },
    ])
    expect(result.conflicts.map(({ row, col, reason }) => [row, col, reason])).toEqual([
      [2, 0, 'conflict'],
      [3, 0, 'conflict'],
    ])
    expect(result.skipped).toBe(2)
    expect(result.series).toBe(false)
  })

  it('protects every source cell when a grouped row appears again in the destination', () => {
    const first = row({ points: 1 })
    const second = row({ points: 3 })
    const range = { top: 0, bottom: 1, left: 0, right: 0 }
    const result = planFill(
      range,
      fillRange(range, { row: 3, col: 0 }),
      [first, second, first, row({})],
      [props[0]!],
      false,
      ctx,
    )
    expect(result.conflicts).toMatchObject([{ row: 2, col: 0, reason: 'conflict' }])
    expect(result.preview.has(2)).toBe(false)
    expect(result.changes).toMatchObject([{ display: 7, sources: [0, 1] }])
    expect(result.inputs.map((source) => source.row_id)).toEqual([first.id, second.id])
  })

  it('fills rightward, skipping computed targets', () => {
    const right = { top: 0, bottom: 0, left: 0, right: 1 }
    const props = [
      prop('a', 'number'),
      prop('b', 'number'),
      prop('c', 'number'),
      prop('d', 'unique_id'),
    ]
    const result = planFill(
      right,
      fillRange(right, { row: 0, col: 3 }),
      [row({ a: 4, b: 8 })],
      props,
      false,
      ctx,
    )
    expect(result.preview.get(0)?.get(2)?.display).toBe(12)
    expect(result.preview.get(0)?.has(3)).toBe(false)
    expect(result.skipped).toBe(1)
  })

  it('does not copy or extrapolate from higher-clearance rows', () => {
    const restricted = [rows[0]!, row(rows[1]!.values, 20), rows[2]!, rows[3]!]
    const series = planFill(source, range, restricted, props, false, ctx)
    expect(series.preview.size).toBe(0)
    expect(series.skipped).toBe(4)
    const copy = planFill(source, range, restricted, props, true, ctx)
    expect(copy.preview.get(2)?.get(0)?.display).toBe(1)
    expect(copy.preview.has(3)).toBe(false)
    expect(copy.skipped).toBe(2)
  })

  it.each([
    ['relation', { id: 'restricted-row', title: 'Restricted fixture title' }],
    ['files', { id: 'restricted-file', file_name: 'restricted-fixture.pdf' }],
  ] as const)('keeps %s references from becoming text in a shared row', (type, item) => {
    const source = { top: 0, bottom: 0, left: 0, right: 0 }
    const props = [prop('references', type), prop('notes', 'text')]
    const rows = [row({ references: [item], notes: 'Shared notes' }), row({})]
    const right = planFill(source, fillRange(source, { row: 0, col: 1 }), rows, props, false, ctx)
    expect(right.preview.size).toBe(0)
    expect(right.skipped).toBe(1)
    const down = planFill(source, fillRange(source, { row: 1, col: 0 }), rows, props, true, ctx)
    expect(down.preview.get(1)?.get(0)?.display).toEqual([item])
  })
})
