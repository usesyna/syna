import { describe, expect, it } from 'vitest'
import type { Property, Row } from '../model/types'
import { HISTORY_LIMIT, planRedo, remember, sameValue } from './history'
import type { HistoryStep } from './history'

const prop = { id: 'p1', name: 'Notes', type: 'text' } as unknown as Property
const row = (value: unknown): Row =>
  ({ id: 'r1', title: 'Row', values: { p1: value } }) as unknown as Row

const step = (before: unknown, after: unknown): HistoryStep => ({
  at: 1,
  entries: [{ row: row(before), prop, before, after }],
})

describe('redo plan', () => {
  it('writes again what the step wrote, where the cell still holds the undone value', () => {
    const plan = planRedo(step('a', 'b'), () => row('a'))
    expect(plan.skipped).toBe(0)
    expect(plan.apply.map((item) => item.display)).toEqual(['b'])
  })

  it('skips a cell that changed since, and says how many', () => {
    const plan = planRedo(step('a', 'b'), () => row('someone else'))
    expect(plan.apply).toEqual([])
    expect(plan.skipped).toBe(1)
  })

  it('treats an empty cell and a missing one as the same', () => {
    expect(sameValue(undefined, null)).toBe(true)
    expect(sameValue(['x'], ['x'])).toBe(true)
    expect(sameValue(['x'], ['y'])).toBe(false)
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
