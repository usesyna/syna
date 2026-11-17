import { describe, expect, it } from 'vitest'
import { highlightRules, stackCards } from './layout'

describe('stackCards', () => {
  const items = [
    { id: 'a', top: 0, height: 100 },
    { id: 'b', top: 40, height: 50 },
    { id: 'c', top: 300, height: 50 },
  ]

  it('pushes overlapping cards down', () => {
    const placed = stackCards(items, null, 8)
    expect([placed.get('a'), placed.get('b'), placed.get('c')]).toEqual([0, 108, 300])
  })

  it('keeps the active card beside its passage and moves the ones above up', () => {
    const placed = stackCards(items, 'b', 8)
    expect([placed.get('a'), placed.get('b'), placed.get('c')]).toEqual([-68, 40, 300])
  })
})

describe('highlightRules', () => {
  it('highlights open threads, the active one more, and skips odd ids', () => {
    const css = highlightRules(['1234-ab', 'x"]{}'], '1234-ab')
    expect(css).toContain('[data-comment-thread="1234-ab"]')
    expect(css).not.toContain('x"]')
    expect(css.split('\n')).toHaveLength(2)
  })
})
