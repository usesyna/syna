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

  it('tints the favicon with the palette and restores the static icon for pine', () => {
    const tokens = document.createElement('style')
    tokens.textContent = `[data-palette-preview='indigo'][data-theme='dark'] {
      --color-mark-tile: #1d1f28; --color-on-mark-tile: #e5eaf2; --color-secondary-text: #b1bdfe;
    }`
    document.head.append(tokens)
    const link = document.createElement('link')
    link.rel = 'icon'
    link.href = '/icon.svg'
    document.head.append(link)
    applyPalette('indigo')
    const tinted = decodeURIComponent(link.getAttribute('href') ?? '')
    expect(tinted).toMatch(/^data:image\/svg\+xml,<svg/)
    expect(tinted).toContain('#b1bdfe')
    expect(tinted).not.toContain('#74d1b5')
    applyPalette('pine')
    expect(link.getAttribute('href')).toBe('/icon.svg')
    link.remove()
    tokens.remove()
  })

  it('leaves pine to the bare tokens and forgets the previous palette', () => {
    applyPalette('indigo')
    applyPalette('pine')
    expect(document.documentElement.dataset.palette).toBeUndefined()
    expect(localStorage.getItem('syna.palette')).toBeNull()
  })
})
