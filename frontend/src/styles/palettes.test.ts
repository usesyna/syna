import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

// WCAG AA for every palette in both themes, computed from the tokens themselves.

const PALETTES = ['pine', 'indigo', 'slate', 'plum', 'ochre', 'brick']

function read(name: string): string {
  return readFileSync(fileURLToPath(new URL(name, import.meta.url)), 'utf8')
}

type Declarations = Map<string, string>

/** Every rule of a stylesheet: its selector and its custom properties. */
function rules(css: string): { selector: string; declarations: Declarations }[] {
  const out: { selector: string; declarations: Declarations }[] = []
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, '')
  for (const match of clean.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const declarations: Declarations = new Map()
    for (const part of match[2]!.split(';')) {
      const colon = part.indexOf(':')
      const name = part.slice(0, colon).trim()
      if (colon > 0 && name.startsWith('--')) {
        declarations.set(name, part.slice(colon + 1).trim())
      }
    }
    out.push({ selector: match[1]!.trim().replace(/\s+/g, ' '), declarations })
  }
  return out
}

function find(css: string, selector: string): Declarations {
  const rule = rules(css).find((r) => r.selector.startsWith(selector))
  if (!rule) throw new Error(`No rule starting with ${selector}`)
  return rule.declarations
}

const tokens = read('./tokens.css')
const palettes = read('./palettes.css')
const pine = {
  light: find(tokens, ":root, [data-theme='light']"),
  dark: find(tokens, "[data-theme='dark']"),
}

function resolve(palette: string, theme: 'light' | 'dark'): Declarations {
  if (palette === 'pine') return pine[theme]
  const own =
    theme === 'light'
      ? find(
          palettes,
          `[data-palette='${palette}'], [data-palette='${palette}'] [data-theme='light']`,
        )
      : find(palettes, `[data-palette='${palette}'][data-theme='dark']`)
  return new Map([...pine[theme], ...own])
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
  const [r, g, b] = channels.map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi! + 0.05) / (lo! + 0.05)
}

// [foreground, background, minimum ratio, what the pair is]
const PAIRS: [string, string, number, string][] = [
  ['--color-fg', '--color-surface', 4.5, 'text on paper'],
  ['--color-fg', '--color-canvas', 4.5, 'text on the canvas'],
  ['--color-fg', '--color-panel', 4.5, 'text on panels'],
  ['--color-fg', '--color-subtle', 4.5, 'text on quiet fills'],
  ['--color-fg-muted', '--color-surface', 4.5, 'secondary copy on paper'],
  ['--color-fg-muted', '--color-panel', 4.5, 'secondary copy on panels'],
  ['--color-fg-subtle', '--color-surface', 4.5, 'meta on paper'],
  ['--color-secondary-text', '--color-surface', 4.5, 'links and accent text on paper'],
  ['--color-secondary-text', '--color-secondary-soft', 4.5, 'accent text on its soft fill'],
  ['--color-on-secondary', '--color-secondary', 4.5, 'text on accent buttons'],
  ['--color-on-secondary', '--color-secondary-hover', 4.5, 'text on hovered accent buttons'],
  ['--color-secondary', '--color-surface', 3, 'accent controls against paper'],
  ['--color-focus', '--color-surface', 3, 'focus ring against paper'],
  ['--color-focus', '--focus-ring-inner', 3, 'focus ring against its gap'],
]

describe.each(PALETTES)('palette %s', (palette) => {
  describe.each(['light', 'dark'] as const)('%s', (theme) => {
    const values = resolve(palette, theme)
    it.each(PAIRS)('%s on %s reaches %d:1 (%s)', (fg, bg, minimum) => {
      const a = values.get(fg)
      const b = values.get(bg)
      expect(a, fg).toMatch(/^#[0-9a-f]{6}$/i)
      expect(b, bg).toMatch(/^#[0-9a-f]{6}$/i)
      const ratio = contrast(a!, b!)
      if (ratio < minimum) {
        throw new Error(
          `${palette} ${theme}: ${fg} ${a} on ${bg} ${b} is ${ratio.toFixed(2)}:1, needs ${minimum}:1`,
        )
      }
    })
  })
})

it('generates a block for every palette but pine', () => {
  for (const palette of PALETTES.filter((p) => p !== 'pine')) {
    expect(palettes).toContain(`[data-palette='${palette}'][data-theme='dark']`)
  }
})
