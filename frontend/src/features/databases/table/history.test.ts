import { describe, expect, it } from 'vitest'
import type { Property, Row } from '../model/types'
import { sameCellValue } from '../model/values'
import { HISTORY_LIMIT, planHistory, remember } from './history'
import type { HistoryStep } from './history'

const prop = { id: 'p1', name: 'Notes', type: 'text' } as unknown as Property
const row = (value: unknown): Row =>
  ({ id: 'r1', title: 'Row', values: { p1: value } }) as unknown as Row

const step = (before: unknown, after: unknown): HistoryStep => ({
  at: 1,
  entries: [{ row: row(before), prop, before, after }],
})

describe('history plan', () => {
  it('writes again what the step wrote, where the cell still holds the undone value', () => {
    const plan = planHistory(step('a', 'b'), new Map([['r1', row('a')]]), 'redo')
    expect(plan.map((item) => item.display)).toEqual(['b'])
  })

  it('undoes by id using the current values, skipping unavailable or changed cells', () => {
    const current = row('b')
    const original = step('a', 'b')
    expect(planHistory(original, new Map([['r1', current]]), 'undo')).toEqual([
      { row: current, prop, display: 'a' },
    ])
    expect(planHistory(original, new Map(), 'undo')).toEqual([])
    const changed = new Map([['r1', row('someone else')]])
    expect(planHistory(original, changed, 'undo')).toEqual([])
    expect(planHistory(original, changed, 'redo')).toEqual([])
  })

  it('treats an empty cell and a missing one as the same', () => {
    expect(sameCellValue(prop, undefined, null)).toBe(true)
    expect(sameCellValue(prop, ['x'], ['x'])).toBe(true)
    expect(sameCellValue(prop, ['x'], ['y'])).toBe(false)
  })
})

describe('history', () => {
  it('keeps the latest steps only', () => {
    const stack: HistoryStep[] = []
    for (let index = 0; index < HISTORY_LIMIT + 5; index += 1) {
      remember(stack, step(index, index + 1))
    }
    expect(stack).toHaveLength(HISTORY_LIMIT)
    expect(stack[0]!.entries[0]!.before).toBe(5)
  })
})
