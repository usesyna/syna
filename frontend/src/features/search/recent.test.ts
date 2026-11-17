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
})
