import { expect, it } from 'vitest'
import { groupWrites } from './groupWrites'
import type { Writer } from './groupWrites'
import type { AuditEvent } from './describe'
import { auditWriter } from './describe'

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

it('keeps what a write did along the way inside its burst, and Syna only between writes', () => {
  const write = { tokenId: 'one', name: 'Import', userId: 'ada', target: 'page' }
  const own = { joins: true, tokenId: 'one', userId: 'ada' }
  const other = { joins: true, tokenId: 'two', userId: 'ada' }
  const syna = { joins: true, target: 'page' }
  // Syna's own event about something else, such as a paused webhook, stays its own row.
  const unrelated = { joins: true }
  const writers: (Writer | null)[] = [
    syna,
    write,
    own,
    syna,
    write,
    own,
    syna,
    null,
    write,
    other,
    write,
    own,
    unrelated,
    write,
  ]
  const events = writers.map((writer, id) => ({ writer, id }))
  const groups = groupWrites(events, (event) => event.writer)
  expect(groups.map((group) => group.items.map((event) => event.id))).toEqual([
    [0],
    [1, 2, 3, 4, 5],
    [6],
    [7],
    [8],
    [9],
    [10, 11],
    [12],
    [13],
  ])
  expect(groups.map((group) => group.writes.map((event) => event.id))).toEqual([
    [],
    [1, 4],
    [],
    [],
    [8],
    [],
    [10],
    [],
    [13],
  ])
  expect(groups.flatMap((group) => group.items)).toEqual(events)
})

it("keeps Syna's event in a burst when the write after it is about the same thing", () => {
  const project = { tokenId: 'one', name: 'Import', userId: 'ada', target: 'project' }
  const page = { ...project, target: 'page' }
  const mirror = { joins: true, target: 'page' }
  const events = [project, mirror, page].map((writer, id) => ({ writer, id }))
  const groups = groupWrites(events, (event) => event.writer)
  expect(groups.map((group) => group.items.map((event) => event.id))).toEqual([[0, 1, 2]])
})

it('follows agent writes with the memory of pages only, not of whiteboards', () => {
  const mirror = (source_type: string) =>
    ({
      action: 'memory_item.update',
      actor: null,
      target_type: 'memory_item',
      target_id: 'm',
      metadata: { kind: 'page', source_type },
    }) as unknown as AuditEvent
  expect(auditWriter(mirror('page'))?.target).toBe('page')
  expect(auditWriter(mirror('whiteboard'))?.target).toBeNull()
})
