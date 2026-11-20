import { afterEach, describe, expect, it } from 'vitest'
import { applyFontPair, currentFontPair, FONT_PAIRS } from './fontPair'

afterEach(() => {
  delete document.documentElement.dataset.font
  localStorage.clear()
})

describe('applyFontPair', () => {
  it('puts the pair on the root and remembers it for the next load', () => {
    applyFontPair('editorial')
    expect(document.documentElement.dataset.font).toBe('editorial')
    expect(localStorage.getItem('syna.font')).toBe('editorial')
    expect(currentFontPair()).toBe('editorial')
  })

  it('leaves Syna to the bare tokens and forgets the previous pair', () => {
    applyFontPair('inter')
    applyFontPair('syna')
    expect(document.documentElement.dataset.font).toBeUndefined()
    expect(localStorage.getItem('syna.font')).toBeNull()
    expect(currentFontPair()).toBe('syna')
  })

  it('knows the four pairs', () => {
    expect(FONT_PAIRS).toEqual(['syna', 'inter', 'editorial', 'system'])
  })
})
