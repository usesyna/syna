import { afterEach, describe, expect, it, vi } from 'vitest'
import { readBacklinksCollapsed, rememberBacklinksCollapsed } from './backlinksPreference'
import { readSubpagesCollapsed, rememberSubpagesCollapsed } from './subpagesPreference'

describe('the sub-pages preference', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('starts shown and remembers the choice of each person on their own', () => {
    expect(readSubpagesCollapsed('ada')).toBe(false)
    rememberSubpagesCollapsed('ada', true)
    expect(readSubpagesCollapsed('ada')).toBe(true)
    expect(readSubpagesCollapsed('grace')).toBe(false)
    rememberSubpagesCollapsed('ada', false)
    expect(readSubpagesCollapsed('ada')).toBe(false)
    expect(localStorage.getItem('syna.subpagesCollapsed.ada')).toBeNull()
  })

  it('is not the fold of the linked from list', () => {
    rememberSubpagesCollapsed('ada', true)
    expect(readBacklinksCollapsed('ada')).toBe(false)
    rememberBacklinksCollapsed('grace', true)
    expect(readSubpagesCollapsed('grace')).toBe(false)
  })

  it('keeps working when the browser refuses its storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(readSubpagesCollapsed('ada')).toBe(false)
    expect(() => rememberSubpagesCollapsed('ada', true)).not.toThrow()
  })
})
