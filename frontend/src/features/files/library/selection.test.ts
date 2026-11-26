import { describe, expect, it } from 'vitest'
import { emptySelection, extend, groupState, toggle, toggleAll, without } from './selection'

const ids = (selection: ReadonlySet<string>) => [...selection].sort()

describe('selection', () => {
  it('toggles one file without changing the set it came from', () => {
    const one = toggle(emptySelection, 'a')
    expect(ids(one)).toEqual(['a'])
    expect(ids(toggle(one, 'a'))).toEqual([])
    expect(emptySelection.size).toBe(0)
  })

  it('chooses a whole batch, or lets it go when it was all chosen', () => {
    const batch = ['a', 'b', 'c']
    const some = toggle(emptySelection, 'b')
    expect(groupState(some, batch)).toBe('some')
    const all = toggleAll(some, batch)
    expect(groupState(all, batch)).toBe('all')
    expect(groupState(toggleAll(all, batch), batch)).toBe('none')
  })

  it('extends a range in the order shown, in both directions', () => {
    const order = ['a', 'b', 'c', 'd', 'e']
    expect(ids(extend(emptySelection, order, 'b', 'd'))).toEqual(['b', 'c', 'd'])
    expect(ids(extend(toggle(emptySelection, 'a'), order, 'e', 'c'))).toEqual(['a', 'c', 'd', 'e'])
    // Without an anchor only the file itself is chosen.
    expect(ids(extend(emptySelection, order, null, 'c'))).toEqual(['c'])
    expect(extend(emptySelection, order, 'a', 'z')).toBe(emptySelection)
  })

  it('drops files that are gone and keeps the same set when none was chosen', () => {
    const chosen = toggleAll(emptySelection, ['a', 'b'])
    expect(ids(without(chosen, ['b', 'x']))).toEqual(['a'])
    expect(without(chosen, ['x'])).toBe(chosen)
  })
})
