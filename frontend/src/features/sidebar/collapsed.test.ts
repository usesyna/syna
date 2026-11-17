import { describe, expect, it } from 'vitest'
import { collapsedKey, readCollapsed, toggled } from './collapsed'

const store = (value: string | null) => ({ getItem: () => value })

describe('folded sidebar sections', () => {
  it('are kept per person and per workspace', () => {
    expect(collapsedKey('u1', 'w1')).not.toBe(collapsedKey('u1', 'w2'))
    expect(collapsedKey('u1', 'w1')).not.toBe(collapsedKey('u2', 'w1'))
  })

  it('read what was stored, and nothing from missing or broken storage', () => {
    expect(readCollapsed(store('["conversations","projects"]'), 'k')).toEqual([
      'conversations',
      'projects',
    ])
    expect(readCollapsed(store(null), 'k')).toEqual([])
    expect(readCollapsed(store('{oops'), 'k')).toEqual([])
    expect(readCollapsed(store('{"a":1}'), 'k')).toEqual([])
    expect(readCollapsed(store('["projects",4]'), 'k')).toEqual(['projects'])
    expect(readCollapsed(undefined, 'k')).toEqual([])
    const refusing = {
      getItem: () => {
        throw new Error('denied')
      },
    }
    expect(readCollapsed(refusing, 'k')).toEqual([])
  })

  it('fold and unfold one section at a time', () => {
    expect(toggled([], 'favourites')).toEqual(['favourites'])
    expect(toggled(['favourites', 'projects'], 'favourites')).toEqual(['projects'])
  })
})
