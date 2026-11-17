import { afterEach, describe, expect, it, vi } from 'vitest'
import { dismiss, isDismissed } from './dismissal'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('dismissal of the setup checklist', () => {
  it('remembers it per person and workspace', () => {
    expect(isDismissed('u1', 'w1')).toBe(false)
    dismiss('u1', 'w1')
    expect(isDismissed('u1', 'w1')).toBe(true)
    expect(isDismissed('u1', 'w2')).toBe(false)
    expect(isDismissed('u2', 'w1')).toBe(false)
  })

  it('survives a browser that refuses storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(isDismissed('u1', 'w1')).toBe(false)
    expect(() => dismiss('u1', 'w1')).not.toThrow()
  })
})
