import { expect, it } from 'vitest'
import { moveMessageSelection } from './listNavigation'
import { appendNewer, upsert } from '../timeline'
import type { Timeline, TimelineMessage } from '../timeline'

it('moves within the filtered list and recovers when the selected conversation disappears', () => {
  const ids = ['one', 'two', 'three']
  expect(moveMessageSelection(ids, null, 1)).toBe('one')
  expect(moveMessageSelection(ids, 'one', 1)).toBe('two')
  expect(moveMessageSelection(ids, 'three', 1)).toBe('three')
  expect(moveMessageSelection(ids, 'one', -1)).toBe('one')
  expect(moveMessageSelection(ids, 'filtered out', -1)).toBe('three')
  expect(moveMessageSelection([], 'one', 1)).toBeNull()
})

it('interleaves source sequences by timestamp and breaks timestamp ties by message id', () => {
  const earlier = {
    id: 'z',
    seq: 90,
    created_at: '2026-11-22T12:00:00Z',
    conversation_id: 'one',
  } as TimelineMessage
  const next = {
    id: 'b',
    seq: 1,
    created_at: '2026-11-22T12:00:00.000001Z',
    conversation_id: 'two',
  } as TimelineMessage
  const tied = {
    id: 'a',
    seq: 91,
    created_at: next.created_at,
    conversation_id: 'one',
  } as TimelineMessage
  const initial: Timeline = {
    items: [earlier],
    hasOlder: false,
    hasNewer: false,
    sourceIds: ['one', 'two'],
  }
  const newer = appendNewer(initial, { items: [next], has_older: false, has_newer: false })
  expect(upsert(newer, tied).items.map((item) => item.id)).toEqual(['z', 'a', 'b'])
})
