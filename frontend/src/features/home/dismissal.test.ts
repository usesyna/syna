import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { dismiss, isDismissed, restore, useChecklistDismissed } from './dismissal'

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

  it('brings it back for that person and workspace only', () => {
    dismiss('u1', 'w1')
    dismiss('u1', 'w2')
    restore('u1', 'w1')
    expect(isDismissed('u1', 'w1')).toBe(false)
    expect(isDismissed('u1', 'w2')).toBe(true)
  })

  it('survives a browser that refuses storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(isDismissed('u1', 'w1')).toBe(false)
    expect(() => dismiss('u1', 'w1')).not.toThrow()
    expect(() => restore('u1', 'w1')).not.toThrow()
  })

  it('tells every part of the screen at once when it is hidden or brought back', () => {
    const checklist = renderHook(() => useChecklistDismissed('u1', 'w1'))
    const cards = renderHook(() => useChecklistDismissed('u1', 'w1'))
    act(() => checklist.result.current[1]())
    expect(cards.result.current[0]).toBe(true)
    act(() => checklist.result.current[2]())
    expect(cards.result.current[0]).toBe(false)
  })

  it('keeps it hidden until the page reloads when storage is refused', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    dismiss('u3', 'w3')
    expect(isDismissed('u3', 'w3')).toBe(true)
  })

  it('keeps it hidden when a full storage refuses the write but still reads', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    dismiss('u4', 'w4')
    expect(isDismissed('u4', 'w4')).toBe(true)
    vi.restoreAllMocks()
    restore('u4', 'w4')
    expect(isDismissed('u4', 'w4')).toBe(false)
  })
})
