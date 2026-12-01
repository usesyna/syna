import { beforeEach, describe, expect, it, vi } from 'vitest'
import { forgetSearch, recentSearches, rememberSearch } from './recent'

describe('recent searches', () => {
  beforeEach(() => localStorage.clear())

  it('keeps the latest first, once, per workspace', () => {
    rememberSearch('w1', 'okta')
    rememberSearch('w1', '  signing   keys ')
    rememberSearch('w1', 'OKTA')
    rememberSearch('w2', 'other')
    expect(recentSearches('w1')).toEqual(['OKTA', 'signing keys'])
    expect(forgetSearch('w1', 'OKTA')).toEqual(['signing keys'])
    expect(forgetSearch('w1')).toEqual([])
    expect(recentSearches('w2')).toEqual(['other'])
  })

  it('merges entries saved before operators, leaving those that now read as operators', () => {
    localStorage.setItem('syna.recentSearches.v2.w1', JSON.stringify(['kind:fact okta']))
    localStorage.setItem(
      'syna.recentSearches.w1',
      JSON.stringify(['kind:fact', 'okta login', 'OKTA LOGIN', 'kind:fact okta']),
    )
    expect(recentSearches('w1')).toEqual(['kind:fact okta', 'okta login'])
    expect(localStorage.getItem('syna.recentSearches.w1')).toBeNull()
    expect(recentSearches('w1')).toEqual(['kind:fact okta', 'okta login'])
  })

  it('keeps the entries saved before operators while the merged list cannot be stored', () => {
    localStorage.setItem('syna.recentSearches.w1', JSON.stringify(['okta']))
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    expect(recentSearches('w1')).toEqual(['okta'])
    write.mockRestore()
    expect(localStorage.getItem('syna.recentSearches.w1')).toBe('["okta"]')
  })

  it('forgets one entry for good while the older list is still stored', () => {
    localStorage.setItem('syna.recentSearches.w1', JSON.stringify(['alpha', 'beta']))
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => {
      throw new Error('quota')
    })
    expect(forgetSearch('w1', 'alpha')).toEqual(['beta'])
    write.mockRestore()
    expect(recentSearches('w1')).toEqual(['beta'])
  })

  it('reads each list on its own when one is damaged', () => {
    localStorage.setItem('syna.recentSearches.v2.w1', JSON.stringify(['okta']))
    localStorage.setItem('syna.recentSearches.w1', '{broken')
    expect(recentSearches('w1')).toEqual(['okta'])
  })

  it('forgets the entries saved before operators too when clearing', () => {
    localStorage.setItem('syna.recentSearches.w1', JSON.stringify(['okta']))
    expect(forgetSearch('w1')).toEqual([])
    expect(recentSearches('w1')).toEqual([])
  })
})
