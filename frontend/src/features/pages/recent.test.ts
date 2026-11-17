import { beforeEach, describe, expect, it } from 'vitest'
import { recentPageIds, rememberPage } from './recent'

describe('recent pages', () => {
  beforeEach(() => localStorage.clear())

  it('keeps the most recent first, once each, up to eight', () => {
    for (const id of ['a', 'b', 'c', 'a']) rememberPage('w', id)
    expect(recentPageIds('w')).toEqual(['a', 'c', 'b'])
    for (let i = 0; i < 10; i++) rememberPage('w', `p${i}`)
    expect(recentPageIds('w')).toHaveLength(8)
    expect(recentPageIds('other')).toEqual([])
  })
})
