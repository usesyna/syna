import { describe, expect, it } from 'vitest'
import { dropPosition, dropTarget, stepTarget } from './drop'
import type { DropRow } from './drop'

// Project p: a (with child a1), b, c.
const row = (id: string, parentId: string | null, next: string | null, ancestors: string[] = []) =>
  ({ id, projectId: 'p', parentId, ancestorIds: ancestors, nextSiblingId: next }) satisfies DropRow
const a = row('a', null, 'b')
const a1 = row('a1', 'a', null, ['a'])
const b = row('b', null, 'c')
const c = row('c', null, null)

describe('dropPosition', () => {
  it('splits a row into before, inside and after', () => {
    expect(dropPosition(2, 30)).toBe('before')
    expect(dropPosition(15, 30)).toBe('inside')
    expect(dropPosition(28, 30)).toBe('after')
  })
})

describe('dropTarget', () => {
  const board = { ...row('w', 'a', null, ['a']), kind: 'whiteboard' as const }
  const db = { ...row('d', null, null), kind: 'database' as const }

  it('never drops anything inside a whiteboard or a database', () => {
    expect(dropTarget(c, board, 'inside')).toBeNull()
    expect(dropTarget(c, db, 'inside')).toBeNull()
    expect(dropTarget(board, db, 'inside')).toBeNull()
  })

  it('moves a whiteboard inside a page, or around a row under a page', () => {
    expect(dropTarget(board, b, 'inside')).toEqual({ parentId: 'b', beforeId: null })
    expect(dropTarget(board, a1, 'before')).toEqual({ parentId: 'a', beforeId: 'a1' })
    expect(dropTarget(c, board, 'before')).toEqual({ parentId: 'a', beforeId: 'w' })
  })

  it('keeps whiteboards out of the top level of the page list', () => {
    expect(dropTarget(board, b, 'before')).toBeNull()
    expect(dropTarget(board, c, 'after')).toBeNull()
  })

  it('does not move a whiteboard into the page it is already in', () => {
    expect(dropTarget(board, a, 'inside')).toBeNull()
  })

  it('moves a whiteboard to a page of another project', () => {
    const other = { ...row('x', null, null), projectId: 'q' }
    expect(dropTarget(board, other, 'inside')).toEqual({
      projectId: 'q',
      parentId: 'x',
      beforeId: null,
    })
  })

  it('places a page before, after or inside another one', () => {
    expect(dropTarget(c, a, 'before')).toEqual({ parentId: null, beforeId: 'a' })
    expect(dropTarget(a, b, 'after')).toEqual({ parentId: null, beforeId: 'c' })
    expect(dropTarget(c, a, 'inside')).toEqual({ parentId: 'a', beforeId: null })
    expect(dropTarget(a1, c, 'after')).toEqual({ parentId: null, beforeId: null })
  })

  it('refuses to put a page inside itself or below its own children', () => {
    expect(dropTarget(a, a, 'inside')).toBeNull()
    expect(dropTarget(a, a1, 'before')).toBeNull()
    expect(dropTarget(a, a1, 'inside')).toBeNull()
  })

  it('ignores drops that change nothing', () => {
    expect(dropTarget(a, b, 'before')).toBeNull()
    expect(dropTarget(b, a, 'after')).toBeNull()
    expect(dropTarget(a1, a, 'inside')).toBeNull()
  })

  it('names the other project when the page changes project', () => {
    const elsewhere = { ...b, projectId: 'q' }
    expect(dropTarget(a, elsewhere, 'inside')).toEqual({
      projectId: 'q',
      parentId: 'b',
      beforeId: null,
    })
  })
})

describe('stepTarget', () => {
  const ids = ['a', 'b', 'c']
  it('moves one place up or down', () => {
    expect(stepTarget(ids, 'b', null, 'up')).toEqual({ parentId: null, beforeId: 'a' })
    expect(stepTarget(ids, 'a', null, 'down')).toEqual({ parentId: null, beforeId: 'c' })
    expect(stepTarget(ids, 'b', null, 'down')).toEqual({ parentId: null, beforeId: null })
  })

  it('stops at the ends of the list', () => {
    expect(stepTarget(ids, 'a', null, 'up')).toBeNull()
    expect(stepTarget(ids, 'c', null, 'down')).toBeNull()
  })
})
