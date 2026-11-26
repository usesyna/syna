import { describe, expect, it } from 'vitest'
import type { FileBatch, ProjectFile } from './api'
import {
  batchUsage,
  dayHeading,
  daysAgo,
  groupByDay,
  initiallyOpen,
  middleTruncate,
  sharedType,
} from './grouping'

const file = (id: string, change: Partial<ProjectFile> = {}): ProjectFile =>
  ({
    id,
    type_group: 'image',
    used_in: { count: 0, first: null },
    ...change,
  }) as ProjectFile

const batch = (id: string, startedAt: string, change: Partial<FileBatch> = {}): FileBatch =>
  ({
    id,
    started_at: startedAt,
    file_count: 1,
    used_count: 0,
    used_summary_page: null,
    duplicate_of: null,
    files: [file(`${id}-1`)],
    more: false,
    ...change,
  }) as FileBatch

describe('groupByDay', () => {
  it('keeps the order and starts a group at each new local day', () => {
    const days = groupByDay([
      batch('c', new Date(2026, 10, 26, 15, 0).toISOString()),
      batch('b', new Date(2026, 10, 26, 9, 30).toISOString()),
      batch('a', new Date(2026, 10, 24, 18, 0).toISOString()),
    ])
    expect(days.map((day) => day.batches.map((item) => item.id))).toEqual([['c', 'b'], ['a']])
    expect(days[0]!.key).toBe('2026-11-26')
  })
})

describe('days and headings', () => {
  const now = new Date(2026, 10, 26, 0, 30)

  it('counts calendar days, not hours', () => {
    expect(daysAgo(new Date(2026, 10, 25, 23, 50), now)).toBe(1)
    expect(daysAgo(new Date(2026, 10, 26, 0, 10), now)).toBe(0)
  })

  it('names today and yesterday and shows the year only for other years', () => {
    expect(dayHeading(new Date(2026, 10, 26, 9), 'en', now)).toEqual({
      relative: 'today',
      date: 'Thursday, November 26',
    })
    expect(dayHeading(new Date(2026, 10, 25, 9), 'it', now).relative).toBe('yesterday')
    expect(dayHeading(new Date(2026, 10, 25, 9), 'it', now).date).toBe('Mercoledì 25 novembre')
    expect(dayHeading(new Date(2025, 2, 3), 'it', now)).toEqual({
      relative: null,
      date: 'Lunedì 3 marzo 2025',
    })
  })
})

describe('sharedType', () => {
  it('names the kind every file shares, and nothing for a mix', () => {
    expect(sharedType([file('a'), file('b')])).toBe('image')
    expect(sharedType([file('a'), file('b', { type_group: 'pdf' })])).toBeNull()
    expect(sharedType([])).toBeNull()
  })
})

describe('batchUsage', () => {
  const page = { id: 'qa', title: 'QA release 2.4' }

  it('says no page when none of the files is used', () => {
    expect(batchUsage(batch('a', '2026-11-26T10:00:00Z'))).toEqual({ kind: 'none' })
  })

  it('names the page when every file is in it and only in it', () => {
    const files = [
      file('1', { used_in: { count: 1, first: page } }),
      file('2', { used_in: { count: 1, first: page } }),
    ]
    expect(
      batchUsage(
        batch('a', '2026-11-26T10:00:00Z', {
          files,
          file_count: 2,
          used_count: 2,
          used_summary_page: page,
        }),
      ),
    ).toEqual({ kind: 'onePage', page })
  })

  it('does not name one page for files spread over several', () => {
    const files = [
      file('1', { used_in: { count: 2, first: page } }),
      file('2', { used_in: { count: 1, first: page } }),
    ]
    expect(
      batchUsage(
        batch('a', '2026-11-26T10:00:00Z', {
          files,
          file_count: 2,
          used_count: 2,
          used_summary_page: page,
        }),
      ),
    ).toEqual({ kind: 'allPages' })
  })

  it('splits a batch partly used', () => {
    expect(
      batchUsage(batch('a', '2026-11-26T10:00:00Z', { file_count: 9, used_count: 4 })),
    ).toEqual({ kind: 'some', used: 4, unused: 5 })
  })
})

describe('initiallyOpen', () => {
  it('opens the newest batch and every duplicate upload', () => {
    const duplicate = { id: 'a', started_at: '2026-11-26T09:00:00Z', page: null }
    expect(
      initiallyOpen([
        batch('c', '2026-11-26T12:00:00Z'),
        batch('b', '2026-11-26T11:00:00Z', { duplicate_of: duplicate }),
        batch('a', '2026-11-26T09:00:00Z'),
      ]),
    ).toEqual(['c', 'b'])
  })
})

describe('middleTruncate', () => {
  it('keeps short names and the extension of long ones', () => {
    expect(middleTruncate('notes.pdf', 20)).toBe('notes.pdf')
    const short = middleTruncate('fix-03-orders-filtro-segnalati-molto-lungo.jpg', 24)
    expect(short).toHaveLength(24)
    expect(short.endsWith('ngo.jpg')).toBe(true)
    expect(short).toContain('…')
  })
})
