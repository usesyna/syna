// Images are always drawn on white, whatever the canvas looks like on this screen.
export const PAPER = '#ffffff'

function channels(hex: string): [number, number, number] | null {
  const match = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex.trim())
  return match
    ? ([1, 2, 3].map((index) => parseInt(match[index]!, 16)) as [number, number, number])
    : null
}

function hex(values: number[]): string {
  return `#${values
    .map((value) =>
      Math.round(Math.min(255, Math.max(0, value)))
        .toString(16)
        .padStart(2, '0'),
    )
    .join('')}`
}

/**
 * The background to give the canvas so that it looks like `surface`. In the dark
 * theme Excalidraw draws through `invert(93%) hue-rotate(180deg)`: the colour is
 * the one that filter turns into the surface.
 */
export function canvasBackground(surface: string, theme: 'light' | 'dark'): string {
  const rgb = channels(surface)
  if (!rgb) return PAPER
  if (theme === 'light') return hex(rgb)
  const [r, g, b] = rgb
  // hue-rotate(180deg) is its own inverse; then undo invert(93%).
  const rotated = [
    -0.574 * r + 1.43 * g + 0.144 * b,
    0.426 * r + 0.43 * g + 0.144 * b,
    0.426 * r + 1.43 * g - 0.856 * b,
  ]
  return hex(rotated.map((value) => (0.93 * 255 - value) / 0.86))
}
