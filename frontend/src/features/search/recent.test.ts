import { beforeEach, describe, expect, it } from 'vitest'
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

  it('moves entries saved before operators over, searched as they were written', () => {
    localStorage.setItem('syna.recentSearches.w1', JSON.stringify(['kind:fact', 'okta login']))
    expect(recentSearches('w1')).toEqual(['"kind:fact"', 'okta login'])
    expect(localStorage.getItem('syna.recentSearches.w1')).toBeNull()
    expect(recentSearches('w1')).toEqual(['"kind:fact"', 'okta login'])
  })
})
