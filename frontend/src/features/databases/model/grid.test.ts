import { describe, expect, it } from 'vitest'
import { keyAction, parseTsv, pasteTargets, rangeOf, toTsv } from './grid'

const size = { rows: 10, cols: 4 }
const options = { page: 5, checkbox: false, editable: true }

describe('the keyboard model of the table', () => {
  it('moves with arrows, and to the edges with the modifier', () => {
    expect(keyAction({ key: 'ArrowDown' }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'move',
      to: { row: 1, col: 0 },
      extend: false,
    })
    expect(keyAction({ key: 'ArrowUp' }, { row: 0, col: 2 }, size, options)).toMatchObject({
      to: { row: 0, col: 2 },
    })
    expect(
      keyAction({ key: 'ArrowRight', mod: true }, { row: 3, col: 0 }, size, options),
    ).toMatchObject({
      to: { row: 3, col: 3 },
    })
    expect(
      keyAction({ key: 'ArrowDown', shift: true }, { row: 3, col: 0 }, size, options),
    ).toMatchObject({
      extend: true,
    })
    expect(keyAction({ key: 'PageDown' }, { row: 8, col: 0 }, size, options)).toMatchObject({
      to: { row: 9, col: 0 },
    })
  })

  it('wraps Tab to the next row and stops at the ends', () => {
    expect(keyAction({ key: 'Tab' }, { row: 0, col: 3 }, size, options)).toMatchObject({
      to: { row: 1, col: 0 },
    })
    expect(keyAction({ key: 'Tab', shift: true }, { row: 1, col: 0 }, size, options)).toMatchObject(
      {
        to: { row: 0, col: 3 },
      },
    )
    expect(keyAction({ key: 'Tab' }, { row: 9, col: 3 }, size, options)).toEqual({ kind: 'none' })
  })

  it('edits with Enter or by typing, toggles checkboxes with Space', () => {
    expect(keyAction({ key: 'Enter' }, { row: 0, col: 0 }, size, options)).toEqual({ kind: 'edit' })
    expect(keyAction({ key: 'a' }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'edit',
      initial: 'a',
    })
    expect(
      keyAction({ key: ' ' }, { row: 0, col: 0 }, size, { ...options, checkbox: true }),
    ).toEqual({
      kind: 'toggle',
    })
    expect(keyAction({ key: 'Enter', shift: true }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'open',
    })
    expect(keyAction({ key: 'Backspace' }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'clear',
    })
    expect(keyAction({ key: ' ', shift: true }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'selectRow',
    })
    expect(keyAction({ key: 'z', mod: true }, { row: 0, col: 0 }, size, options)).toEqual({
      kind: 'undo',
    })
    const at = { row: 0, col: 0 }
    expect(keyAction({ key: 'Z', mod: true, shift: true }, at, size, options)).toEqual({
      kind: 'redo',
    })
    expect(keyAction({ key: 'y', mod: true }, at, size, options)).toEqual({ kind: 'redo' })
    expect(keyAction({ key: 'y' }, at, size, { ...options, editable: false })).toEqual({
      kind: 'none',
    })
  })

  it('never edits for readers', () => {
    const reader = { ...options, editable: false }
    expect(keyAction({ key: 'a' }, { row: 0, col: 0 }, size, reader)).toEqual({ kind: 'none' })
    expect(keyAction({ key: 'Enter' }, { row: 0, col: 0 }, size, reader)).toEqual({ kind: 'open' })
    expect(keyAction({ key: 'Delete' }, { row: 0, col: 0 }, size, reader)).toEqual({ kind: 'none' })
  })
})

describe('copy and paste', () => {
  it('round-trips tabs, line breaks and quotes', () => {
    const cells = [
      ['a', 'b\tc'],
      ['line\nbreak', 'say "hi"'],
    ]
    expect(parseTsv(toTsv(cells))).toEqual(cells)
    expect(parseTsv('x\ty\r\n1\t2\r\n')).toEqual([
      ['x', 'y'],
      ['1', '2'],
    ])
  })

  it('pastes from the cursor, clipped to the table', () => {
    const targets = pasteTargets([['1', '2', '3']], { row: 9, col: 2 }, null, size)
    expect(targets).toEqual([
      { row: 9, col: 2, text: '1' },
      { row: 9, col: 3, text: '2' },
    ])
  })

  it('pastes a block at the cursor even when a selection extends left of it', () => {
    const cursor = { row: 2, col: 1 }
    const selection = rangeOf({ row: 1, col: 0 }, cursor)
    expect(pasteTargets([['a', 'b']], cursor, selection, size)).toEqual([
      { row: 2, col: 1, text: 'a' },
      { row: 2, col: 2, text: 'b' },
    ])
  })

  it('fills a selection with one copied cell', () => {
    const targets = pasteTargets(
      [['x']],
      { row: 1, col: 1 },
      rangeOf({ row: 0, col: 0 }, { row: 1, col: 1 }),
      size,
    )
    expect(targets).toHaveLength(4)
    expect(targets.every((target) => target.text === 'x')).toBe(true)
  })
})
