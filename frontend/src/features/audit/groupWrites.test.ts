import { expect, it } from 'vitest'
import { groupWrites } from './groupWrites'
import type { Writer } from './groupWrites'

it('groups adjacent writes without sorting, dropping, or crossing an actor boundary', () => {
  const agent = { tokenId: 'one', name: 'Import', userId: 'ada' }
  const writers: (Writer | null)[] = [
    agent,
    agent,
    { ...agent, name: 'Another client' },
    { ...agent, tokenId: 'two' },
    { ...agent, tokenId: 'two', userId: 'bob' },
    null,
    agent,
    null,
    agent,
  ]
  const events = writers.map((writer, id) => ({ writer, id }))
  const groups = groupWrites(events, (event) => event.writer)
  expect(groups.map((group) => group.items.map((event) => event.id))).toEqual([
    [0, 1],
    [2],
    [3],
    [4],
    [5],
    [6],
    [7],
    [8],
  ])
  expect(groups.flatMap((group) => group.items)).toEqual(events)
})

it('uses a name only without a token and leaves unknown writers separate', () => {
  const writers = [
    { tokenId: 'Import' },
    { name: 'Import' },
    { name: 'Import' },
    { name: 'Review' },
    {},
    {},
    { assistant: true },
    { assistant: true },
  ]
  expect(groupWrites(writers, (writer) => writer).map((group) => group.items.length)).toEqual([
    1, 2, 1, 1, 1, 2,
  ])
  expect(groupWrites([], () => null)).toEqual([])
})
