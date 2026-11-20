import { afterEach, describe, expect, it } from 'vitest'
import { applyTextSize } from './textSize'

afterEach(() => {
  document.documentElement.style.fontSize = ''
  localStorage.clear()
})

describe('applyTextSize', () => {
  it('sets the root font size and remembers it for the next load', () => {
    applyTextSize(125)
    expect(document.documentElement.style.fontSize).toBe('125%')
    expect(localStorage.getItem('syna.textSize')).toBe('125')
  })

  it('leaves 100 to the default and forgets the previous size', () => {
    applyTextSize(90)
    applyTextSize(100)
    expect(document.documentElement.style.fontSize).toBe('')
    expect(localStorage.getItem('syna.textSize')).toBeNull()
  })
})
