import { afterEach, describe, expect, it, vi } from 'vitest'
import { hide, isHidden, isMissing } from './services'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('isMissing', () => {
  it('reads the flag the instance reports for each service', () => {
    expect(isMissing('model', { chat_model: false, email: true })).toBe(true)
    expect(isMissing('model', { chat_model: true, email: false })).toBe(false)
    expect(isMissing('email', { chat_model: true, email: false })).toBe(true)
  })

  it('claims nothing while the instance has not said', () => {
    expect(isMissing('model', undefined)).toBeUndefined()
    expect(isMissing('email', null)).toBeUndefined()
    expect(isMissing('email', {})).toBeUndefined()
  })
})

describe('hiding a notice', () => {
  it('is remembered for the person and the place it was shown', () => {
    expect(isHidden('u1', 'model', 'ask')).toBe(false)
    hide('u1', 'model', 'ask')
    expect(isHidden('u1', 'model', 'ask')).toBe(true)
    expect(isHidden('u1', 'model', 'living')).toBe(false)
    expect(isHidden('u2', 'model', 'ask')).toBe(false)
  })

  it('survives a browser that refuses storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(isHidden('u1', 'email', 'invite')).toBe(false)
  })
})
