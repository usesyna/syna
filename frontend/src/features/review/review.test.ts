import { afterEach, describe, expect, it, vi } from 'vitest'
import { approveAll, currentSafeSelection, isSafeToBulkApprove, sendDecision } from './api'
import type { ReviewEntry } from './api'
import { highlight, keywords } from './highlight'

function entry(evidence: Partial<ReviewEntry['evidence'][number]>[], reports = 0): ReviewEntry {
  return {
    item: {
      id: 'fact-id',
      kind: 'fact',
      review_status: 'pending',
      review_revision: 'current',
      evidence_changed: false,
      evidence_lost: false,
    },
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

  it('excludes facts awaiting evidence confirmation even when their sources are unchanged', () => {
    const fact = entry([{}])
    fact.item.evidence_changed = true
    expect(isSafeToBulkApprove(fact)).toBe(false)
  })

  it('excludes facts that lost evidence even when their remaining sources are unchanged', () => {
    const fact = entry([{}])
    const afterPurge = { ...fact, item: { ...fact.item, evidence_lost: true } }
    expect(isSafeToBulkApprove(afterPurge)).toBe(false)
    expect(currentSafeSelection([fact], [afterPurge])).toEqual([])
  })
})

describe('approval requests', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends null when the reviewer clears a title', async () => {
    const fact = entry([{}])
    const fetch = vi.fn(async (request: Request) => {
      expect(await request.json()).toEqual({
        decision: 'approve',
        review_revision: 'current',
        title: null,
        body: 'Statement',
      })
      return Response.json({})
    })
    vi.stubGlobal('fetch', fetch)

    await sendDecision(fact, 'approve', {
      title: null,
      body: 'Statement',
      reviewRevision: 'current',
    })

    expect(fetch).toHaveBeenCalledOnce()
  })

  it('sends the revision the edit was based on and each bulk entry’s revision', async () => {
    const sent: unknown[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      sent.push(await request.json())
      return Response.json({})
    })
    const fact = entry([{}])

    await sendDecision(fact, 'approve')
    await sendDecision(fact, 'approve', {
      title: 'Corrected',
      body: 'New body',
      reviewRevision: 'before-refetch',
    })
    await approveAll([fact])

    expect(sent).toEqual([
      { decision: 'approve', review_revision: 'current' },
      {
        decision: 'approve',
        review_revision: 'before-refetch',
        title: 'Corrected',
        body: 'New body',
      },
      {
        safe_only: true,
        decisions: [{ item_id: 'fact-id', decision: 'approve', review_revision: 'current' }],
      },
    ])
  })
})

describe('currentSafeSelection', () => {
  it('keeps only original facts that are still pending, safe and at the same revision', () => {
    function namedFact(id: string) {
      const fact = entry([{}])
      fact.item.id = id
      return fact
    }
    const rejected = namedFact('rejected')
    const missing = namedFact('missing')
    const stale = namedFact('stale')
    const unsafe = namedFact('unsafe')
    const unchanged = namedFact('unchanged')
    const added = namedFact('added')
    const current = [
      { ...rejected, item: { ...rejected.item, review_status: 'rejected' as const } },
      { ...stale, item: { ...stale.item, review_revision: 'new' } },
      { ...unsafe, item: { ...unsafe.item, evidence_changed: true } },
      unchanged,
      added,
    ]
    expect(currentSafeSelection([rejected, missing, stale, unsafe, unchanged], current)).toEqual([
      unchanged,
    ])
    expect(currentSafeSelection([rejected], current)).toEqual([])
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
