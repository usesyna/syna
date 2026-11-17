import { describe, expect, it } from 'vitest'
import { canvasBackground, PAPER } from './canvasColor'

/** What Excalidraw's dark theme makes of a colour: invert(93%) then hue-rotate(180deg). */
function darkFilter(hex: string): number[] {
  const [r, g, b] = [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16)) as [
    number,
    number,
    number,
  ]
  const inverted = [r, g, b].map((value) => 0.93 * (255 - value) + 0.07 * value) as [
    number,
    number,
    number,
  ]
  const [x, y, z] = inverted
  return [
    -0.574 * x + 1.43 * y + 0.144 * z,
    0.426 * x + 0.43 * y + 0.144 * z,
    0.426 * x + 1.43 * y - 0.856 * z,
  ]
}

describe('canvasBackground', () => {
  it('is the surface itself in the light theme', () => {
    expect(canvasBackground(' #fcfdfb', 'light')).toBe('#fcfdfb')
  })

  it('turns into the surface through the dark filter of the canvas', () => {
    const shown = darkFilter(canvasBackground('#151c1a', 'dark'))
    ;[21, 28, 26].forEach((expected, index) => expect(shown[index]).toBeCloseTo(expected, -1))
  })

  it('falls back to white for a colour it cannot read', () => {
    expect(canvasBackground('rgb(1 2 3)', 'dark')).toBe(PAPER)
  })
})
