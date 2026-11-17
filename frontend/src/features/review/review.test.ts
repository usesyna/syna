import { describe, expect, it } from 'vitest'
import { isSafeToBulkApprove } from './api'
import type { ReviewEntry } from './api'
import { highlight, keywords } from './highlight'

function entry(evidence: Partial<ReviewEntry['evidence'][number]>[], reports = 0): ReviewEntry {
  return {
    item: { kind: 'fact', review_status: 'pending' },
    body: 'x',
    evidence: evidence.map((item) => ({ state: 'available', changed: false, ...item })),
    reports: Array.from({ length: reports }, () => ({})),
  } as unknown as ReviewEntry
}

describe('isSafeToBulkApprove', () => {
  it('only takes facts whose sources are all readable and unchanged', () => {
    expect(isSafeToBulkApprove(entry([{}]))).toBe(true)
    expect(isSafeToBulkApprove(entry([]))).toBe(false)
    expect(isSafeToBulkApprove(entry([{}, { state: 'restricted' }]))).toBe(false)
    expect(isSafeToBulkApprove(entry([{ changed: true }]))).toBe(false)
    expect(isSafeToBulkApprove(entry([{}], 1))).toBe(false)
  })
})

describe('highlight', () => {
  it('marks the meaningful words a fact shares with its source', () => {
    const words = keywords('Signing keys rotate every 90 days')
    expect(words).toEqual(['signing', 'keys', 'rotate', 'days'])
    const parts = highlight('We rotate the Signing keys.', words)
    expect(parts.filter((part) => part.match).map((part) => part.text)).toEqual([
      'rotate',
      'Signing',
      'keys',
    ])
    expect(parts.map((part) => part.text).join('')).toBe('We rotate the Signing keys.')
  })
})
