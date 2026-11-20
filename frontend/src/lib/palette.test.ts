import { afterEach, describe, expect, it } from 'vitest'
import { applyPalette } from './palette'

afterEach(() => {
  delete document.documentElement.dataset.palette
  localStorage.clear()
})

describe('applyPalette', () => {
  it('puts the palette on the root and remembers it for the next load', () => {
    applyPalette('plum')
    expect(document.documentElement.dataset.palette).toBe('plum')
    expect(localStorage.getItem('syna.palette')).toBe('plum')
  })

  it('leaves pine to the bare tokens and forgets the previous palette', () => {
    applyPalette('indigo')
    applyPalette('pine')
    expect(document.documentElement.dataset.palette).toBeUndefined()
    expect(localStorage.getItem('syna.palette')).toBeNull()
  })
})
