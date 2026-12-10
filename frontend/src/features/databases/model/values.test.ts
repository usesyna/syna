import { describe, expect, it } from 'vitest'
import type { Property } from './types'
import {
  cellText,
  formatDate,
  formatNumber,
  parseCellText,
  parseDateText,
  parseNumber,
  relativeDay,
  rowAgent,
  writeValueOf,
} from './values'
import type { PasteContext } from './values'

const prop = (type: Property['type'], config: Record<string, unknown> = {}): Property => ({
  id: 'p',
  name: 'P',
  type,
  config,
  deleted_at: null,
})

const ctx: PasteContext = {
  locale: 'en-US',
  userName: (id) => (id === 'u1' ? 'Ada Lovelace' : undefined),
  userIdByName: (name) => (name.toLowerCase() === 'ada lovelace' ? 'u1' : undefined),
}

describe('numbers', () => {
  it('formats with the chosen format and decimals', () => {
    expect(formatNumber(1234.5, { format: 'number' }, 'en-US')).toBe('1234.5')
    expect(formatNumber(1234.5, { format: 'number_with_commas' }, 'en-US')).toBe('1,234.5')
    expect(formatNumber(1234.5, { format: 'number_with_commas', precision: 0 }, 'it-IT')).toBe(
      '1.235',
    )
    expect(formatNumber(12, { format: 'percent' }, 'en-US')).toBe('12%')
    expect(formatNumber(12345.5, { format: 'euro', precision: 2 }, 'it-IT')).toMatch(
      /12\.345,50\s€/,
    )
    expect(formatNumber(10, { format: 'dollar', precision: 0 }, 'en-US')).toBe('$10')
  })

  it('reads numbers in the conventions of the locale', () => {
    expect(parseNumber('1,234.5', 'en-US')).toBe(1234.5)
    expect(parseNumber('1.234,5', 'it-IT')).toBe(1234.5)
    expect(parseNumber('3,5', 'it-IT')).toBe(3.5)
    expect(parseNumber('3.5', 'it-IT')).toBe(3.5)
    expect(parseNumber('1.000', 'it-IT')).toBe(1000)
    expect(parseNumber('€ 12', 'en-US')).toBe(12)
    expect(parseNumber('-4', 'en-US')).toBe(-4)
    expect(parseNumber('12 %', 'en-US')).toBe(12)
    expect(parseNumber('abc', 'en-US')).toBeNull()
    expect(parseNumber('', 'en-US')).toBeNull()
  })
})

describe('dates', () => {
  it('formats days and spans', () => {
    expect(formatDate({ start: '2026-11-17', end: null }, { date_format: 'iso' }, 'en-US')).toBe(
      '2026-11-17',
    )
    expect(
      formatDate({ start: '2026-11-17', end: '2026-11-20' }, { date_format: 'full' }, 'en-US'),
    ).toBe('Nov 17, 2026 → Nov 20, 2026')
  })

  it('says close days in words', () => {
    const now = new Date(2026, 10, 17, 10)
    expect(relativeDay(new Date(2026, 10, 18), 'en-US', now)).toBe('Tomorrow')
    expect(relativeDay(new Date(2026, 10, 17), 'it-IT', now)).toBe('Oggi')
    expect(relativeDay(new Date(2026, 10, 14), 'en-US', now)).toBe('3 days ago')
  })

  it('reads typed dates', () => {
    expect(parseDateText('2026-12-01', 'en-US')).toEqual({ start: '2026-12-01', end: null })
    expect(parseDateText('12/01/2026', 'en-US')).toEqual({ start: '2026-12-01', end: null })
    expect(parseDateText('01/12/2026', 'it-IT')).toEqual({ start: '2026-12-01', end: null })
    expect(parseDateText('2026-12-01 → 2026-12-03', 'en-US')).toEqual({
      start: '2026-12-01',
      end: '2026-12-03',
    })
    expect(parseDateText('31/02/2026', 'it-IT')).toBeNull()
  })
})

describe('cells as text', () => {
  const options = {
    options: [
      { id: 'a', name: 'Alpha', color: 'blue' },
      { id: 'b', name: 'Beta', color: 'red' },
    ],
  }

  it('renders every type', () => {
    expect(cellText(prop('select', options), 'b', ctx)).toBe('Beta')
    expect(cellText(prop('multi_select', options), ['a', 'b'], ctx)).toBe('Alpha, Beta')
    expect(cellText(prop('checkbox'), true, ctx)).toBe('✓')
    expect(cellText(prop('person'), ['u1'], ctx)).toBe('Ada Lovelace')
    expect(cellText(prop('unique_id', { prefix: 'TASK' }), 12, ctx)).toBe('TASK-12')
    expect(cellText(prop('relation'), [{ id: 'r', title: 'Spec', icon: null }], ctx)).toBe('Spec')
    expect(
      cellText(
        prop('page'),
        [
          { id: 'a', title: 'Handbook', icon: null },
          { id: 'b', title: 'Plan', icon: null },
        ],
        ctx,
      ),
    ).toBe('Handbook, Plan')
    expect(cellText(prop('formula'), { type: 'number', value: 3 }, ctx)).toBe('3')
    expect(cellText(prop('formula'), { error: 'Division by zero' }, ctx)).toBe('')
  })

  it('reads pasted text per type', () => {
    expect(parseCellText(prop('number'), '1,5', { ...ctx, locale: 'it-IT' })).toEqual({
      value: 1.5,
    })
    expect(parseCellText(prop('number'), 'nope', ctx)).toBeUndefined()
    expect(parseCellText(prop('checkbox'), 'yes', ctx)).toEqual({ value: true })
    expect(parseCellText(prop('select', options), 'alpha', ctx)).toEqual({ value: 'a' })
    expect(parseCellText(prop('select', options), 'Gamma', ctx)).toEqual({
      value: 'Gamma',
      newOptions: ['Gamma'],
    })
    expect(parseCellText(prop('status', options), 'Gamma', ctx)).toBeUndefined()
    expect(parseCellText(prop('multi_select', options), 'Beta, Delta', ctx)).toEqual({
      value: ['b', 'Delta'],
      newOptions: ['Delta'],
    })
    expect(parseCellText(prop('person'), 'Ada Lovelace', ctx)).toEqual({ value: ['u1'] })
    expect(parseCellText(prop('date'), '2026-01-02', ctx)).toEqual({
      value: { start: '2026-01-02', end: null },
    })
    expect(parseCellText(prop('title'), '  Two   words ', ctx)).toEqual({ value: 'Two words' })
  })
})

describe('pasting people whose names overlap', () => {
  const ids: Record<string, string> = {
    rossi: 'u1',
    andrea: 'u2',
    'rossi, andrea': 'u3',
    'ada lovelace': 'u4',
  }
  const overlapping: PasteContext = { ...ctx, userIdByName: (name) => ids[name.toLowerCase()] }

  it('leaves the cell alone when the text is both a full name and a list', () => {
    expect(parseCellText(prop('person'), 'Rossi, Andrea', overlapping)).toBeUndefined()
  })

  it('leaves the cell alone when a list part is a shared name', () => {
    const shared: PasteContext = {
      ...ctx,
      userIdByName: (name) =>
        ({ rossi: 'u1', andrea: null, 'rossi, andrea': 'u3' })[name.toLowerCase()],
    }
    expect(parseCellText(prop('person'), 'Rossi, Andrea', shared)).toBeUndefined()
  })

  it('still reads a full name and a plain list', () => {
    expect(parseCellText(prop('person'), 'Ada Lovelace', overlapping)).toEqual({ value: ['u4'] })
    expect(parseCellText(prop('person'), 'Rossi, Ada Lovelace', overlapping)).toEqual({
      value: ['u1', 'u4'],
    })
  })
})

describe('page cells', () => {
  it('show page titles and are written as page ids', () => {
    const value = [{ id: 'a', title: 'Handbook', icon: null }]
    expect(writeValueOf(prop('page'), value)).toEqual(['a'])
  })
})

describe('rowAgent', () => {
  const row = {
    created_by_agent: { agent: 'mcp', client_name: 'Claude Code' },
    updated_by_agent: null,
  } as const

  it('follows the property: creation for created by, last change for last edited by', () => {
    expect(rowAgent(row, { type: 'created_by' })).toEqual({
      agent: 'mcp',
      client_name: 'Claude Code',
    })
    expect(rowAgent(row, { type: 'last_edited_by' })).toBeNull()
    expect(rowAgent(row, { type: 'person' })).toBeNull()
    expect(rowAgent({}, { type: 'created_by' })).toBeNull()
  })
})
