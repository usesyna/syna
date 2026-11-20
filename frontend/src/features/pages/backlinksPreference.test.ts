import { afterEach, describe, expect, it, vi } from 'vitest'
import { readBacklinksCollapsed, rememberBacklinksCollapsed } from './backlinksPreference'

describe('the linked from preference', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('starts shown and remembers the choice of each person on their own', () => {
    expect(readBacklinksCollapsed('ada')).toBe(false)
    rememberBacklinksCollapsed('ada', true)
    expect(readBacklinksCollapsed('ada')).toBe(true)
    expect(readBacklinksCollapsed('grace')).toBe(false)
    rememberBacklinksCollapsed('ada', false)
    expect(readBacklinksCollapsed('ada')).toBe(false)
    expect(localStorage.getItem('syna.backlinksCollapsed.ada')).toBeNull()
  })

  it('keeps working when the browser refuses its storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(readBacklinksCollapsed('ada')).toBe(false)
    expect(() => rememberBacklinksCollapsed('ada', true)).not.toThrow()
    expect(() => rememberBacklinksCollapsed('ada', false)).not.toThrow()
  })
})
