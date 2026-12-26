// Generates src/styles/palettes.css from the pine tokens in src/styles/tokens.css.
//
// Pine is the default palette and has no block: its values are tokens.css itself.
// Every other palette turns the pine colours (the green accent and the green tint
// of the neutrals) to its own hue in OKLCH. Each colour keeps the chroma of its
// pine counterpart, scaled per palette, and the WCAG luminance of its pine
// counterpart, so every contrast ratio of the pine scale holds in every palette.
// Coral, the semantic states, sources and identities keep their own colours.
//
// The same mapping also writes backend/src/syna/palette_colors.py: for every colour
// of the e-mail template (backend/src/syna/mail.py) the colour it takes in each
// palette, so e-mails follow the instance palette from the same source of truth.
//
// Run with `pnpm gen:palettes` after changing tokens.css, a palette or the e-mail colours.

import { readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import prettier from 'prettier'

const TOKENS = fileURLToPath(new URL('../src/styles/tokens.css', import.meta.url))
const OUTPUT = fileURLToPath(new URL('../src/styles/palettes.css', import.meta.url))
const MAIL = fileURLToPath(new URL('../../backend/src/syna/mail.py', import.meta.url))
const MAIL_OUTPUT = fileURLToPath(
  new URL('../../backend/src/syna/palette_colors.py', import.meta.url),
)

// The hue of the pine accent (--color-secondary in light). Each palette rotates
// every pine colour by the same angle, so the neutrals keep their offset to it.
const PINE_HUE = 172

/** hue: the accent hue in OKLCH; accent and neutral: chroma factors against pine. */
export const PALETTES = {
  indigo: { hue: 276, accent: 1.5, neutral: 1 },
  slate: { hue: 245, accent: 0.55, neutral: 0.9 },
  plum: { hue: 335, accent: 1.15, neutral: 1 },
  ochre: { hue: 72, accent: 1, neutral: 1 },
  brick: { hue: 28, accent: 1, neutral: 1 },
}

// Variables that keep their colour in every palette.
const FIXED = [
  /^--color-accent/,
  /^--color-on-accent$/,
  /^--color-(success|warning|danger|info)/,
  /^--color-on-(danger|identity)$/,
  /^--level-(restricted|confidential)/,
  /^--source-(?!generic)/,
  /^--identity-/,
]

// Pine colours sit in this hue band; whites, blacks and coral fall outside it.
const TINT_HUES = [100, 220]
const MIN_CHROMA = 0.001
// Below this chroma a colour is a tinted neutral, above it part of the accent.
const ACCENT_CHROMA = 0.04

// --- Colour math: sRGB, OKLab, WCAG luminance ---

const toLinear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
const toGamma = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055)

function rgbToOklch([r, g, b]) {
  const [lr, lg, lb] = [r, g, b].map((v) => toLinear(v / 255))
  const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb)
  const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb)
  const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb)
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s
  const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s
  const bb = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s
  const C = Math.hypot(a, bb)
  const H = ((Math.atan2(bb, a) * 180) / Math.PI + 360) % 360
  return [L, C, H]
}

/** Linear sRGB (unclamped) of an OKLCH colour. */
function oklchToLinear([L, C, H]) {
  const a = C * Math.cos((H * Math.PI) / 180)
  const b = C * Math.sin((H * Math.PI) / 180)
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ]
}

const inGamut = (lin) => lin.every((v) => v >= -1e-6 && v <= 1 + 1e-6)
const luminanceOfLinear = ([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b
const luminance = (rgb) => luminanceOfLinear(rgb.map((v) => toLinear(v / 255)))

/** The OKLCH lightness at which (C, H) has luminance Y, or null when out of reach. */
function lightnessFor(Y, C, H) {
  let lo = 0
  let hi = 1
  for (let i = 0; i < 60; i++) {
    const mid = (lo + hi) / 2
    if (luminanceOfLinear(oklchToLinear([mid, C, H])) < Y) lo = mid
    else hi = mid
  }
  const L = (lo + hi) / 2
  return inGamut(oklchToLinear([L, C, H])) ? L : null
}

/** The colour at hue H and chroma C (reduced until it fits sRGB) with the luminance of rgb. */
function retint(rgb, H, C) {
  const Y = luminance(rgb)
  let chroma = C
  for (let i = 0; i < 200; i++) {
    const L = lightnessFor(Y, chroma, H)
    if (L !== null) return toRgb(oklchToLinear([L, chroma, H]))
    chroma *= 0.97
  }
  return rgb
}

const toRgb = (lin) =>
  lin.map((v) => Math.round(Math.min(1, Math.max(0, toGamma(Math.max(0, v)))) * 255))

/** The palette version of a pine colour, or the colour itself when it is not pine. */
function mapColour(rgb, palette) {
  const [, C, H] = rgbToOklch(rgb)
  if (C < MIN_CHROMA || H < TINT_HUES[0] || H > TINT_HUES[1]) return rgb
  const factor = C >= ACCENT_CHROMA ? palette.accent : palette.neutral
  const hue = (H + palette.hue - PINE_HUE + 360) % 360
  return retint(rgb, hue, C * factor)
}

// --- CSS ---

const hex = (rgb) => '#' + rgb.map((v) => v.toString(16).padStart(2, '0')).join('')
const parseHex = (value) => [1, 3, 5].map((i) => parseInt(value.slice(i, i + 2), 16))

function mapValue(value, palette) {
  return value
    .replace(/#[0-9a-fA-F]{6}\b/g, (m) => hex(mapColour(parseHex(m), palette)))
    .replace(/rgba\(\s*(\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\s*\)/g, (_, r, g, b, a) => {
      const [nr, ng, nb] = mapColour([+r, +g, +b], palette)
      return `rgba(${nr}, ${ng}, ${nb}, ${a})`
    })
    .replace(/values='0 0 0 0 ([\d.]+) 0 0 0 0 ([\d.]+) 0 0 0 0 ([\d.]+) /, (_, r, g, b) => {
      // The grain of the canvas: an SVG colour matrix in 0 to 1.
      const out = mapColour(
        [r, g, b].map((v) => Math.round(+v * 255)),
        palette,
      )
      const unit = out.map((v) => String(+(v / 255).toFixed(2)).replace(/^0\./, '.'))
      return `values='0 0 0 0 ${unit[0]} 0 0 0 0 ${unit[1]} 0 0 0 0 ${unit[2]} `
    })
}

/** The declarations of the first rule whose selector starts with `selector`. */
export function readBlock(css, selector) {
  const start = css.indexOf(selector)
  if (start < 0) throw new Error(`No rule ${selector} in tokens.css`)
  const open = css.indexOf('{', start)
  const close = css.indexOf('\n}', open)
  const body = css.slice(open + 1, close).replace(/\/\*[\s\S]*?\*\//g, '')
  const declarations = new Map()
  for (const part of body.split(';')) {
    const colon = part.indexOf(':')
    if (colon < 0) continue
    const name = part.slice(0, colon).trim()
    if (!name.startsWith('--')) continue
    declarations.set(
      name,
      part
        .slice(colon + 1)
        .replace(/\s+/g, ' ')
        .trim(),
    )
  }
  return declarations
}

function overrides(declarations, palette) {
  const changed = new Map()
  for (const [name, value] of declarations) {
    if (FIXED.some((pattern) => pattern.test(name))) continue
    const mapped = mapValue(value, palette)
    if (mapped !== value) changed.set(name, mapped)
  }
  return changed
}

const rule = (selectors, declarations) =>
  `${selectors.join(',\n')} {\n${[...declarations].map(([n, v]) => `  ${n}: ${v};`).join('\n')}\n}`

// A preview (the swatches of the palette picker) shows a palette and a theme
// whatever the root carries; the repeated attribute outweighs the root rules.
const preview = (name, theme) =>
  `[data-palette-preview='${name}'][data-palette-preview][data-theme='${theme}']`

/** The Python module with the colours of the e-mail template in every palette. */
function mailColours(light) {
  const identities = new Set([1, 2, 3, 4, 5, 6].map((n) => light.get(`--identity-${n}`)))
  const used = [...new Set(readFileSync(MAIL, 'utf8').match(/#[0-9A-Fa-f]{6}\b/g) ?? [])].filter(
    (value) => !identities.has(value.toLowerCase()),
  )
  const blocks = Object.entries(PALETTES).map(([name, palette]) => {
    const pairs = used
      .map((value) => [value.toUpperCase(), hex(mapColour(parseHex(value), palette)).toUpperCase()])
      .filter(([from, to]) => from !== to)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([from, to]) => `        "${from}": "${to}",`)
    return `    "${name}": {\n${pairs.join('\n')}\n    },`
  })
  return `"""The colours of the e-mail template in every palette, generated by
frontend/scripts/palettes.mjs: do not edit by hand.

For each palette, the pine colour of the template (light and dark) and the colour it takes.
Pine is the template itself. Colours that stay the same in a palette are not listed.
"""

COLOURS: dict[str, dict[str, str]] = {
${blocks.join('\n')}
}
`
}

async function main() {
  const css = readFileSync(TOKENS, 'utf8')
  const light = readBlock(css, ':root,\n[data-theme=')
  const dark = readBlock(css, "[data-theme='dark'] {")
  const tinted = { light: new Set(), dark: new Set() }
  const blocks = Object.entries(PALETTES).map(([name, palette]) => {
    const p = `[data-palette='${name}']`
    const own = { light: overrides(light, palette), dark: overrides(dark, palette) }
    for (const theme of ['light', 'dark'])
      for (const key of own[theme].keys()) tinted[theme].add(key)
    return [
      `/* ${name} */`,
      rule([p, `${p} [data-theme='light']`, preview(name, 'light')], own.light),
      rule(
        [`${p}[data-theme='dark']`, `${p} [data-theme='dark']`, preview(name, 'dark')],
        own.dark,
      ),
    ].join('\n\n')
  })
  const pick = (declarations, names) => new Map([...names].map((n) => [n, declarations.get(n)]))
  const pine = [
    '/* pine, for previews only: the root takes it from tokens.css */',
    rule([preview('pine', 'light')], pick(light, tinted.light)),
    rule([preview('pine', 'dark')], pick(dark, tinted.dark)),
  ].join('\n\n')
  const header = `/*
 * Instance colour palettes, generated by scripts/palettes.mjs: do not edit by hand.
 *
 * Pine is the default and lives in tokens.css. Each other palette, chosen by
 * data-palette on the root, overrides only the pine accent and the tinted
 * neutrals, for light and dark. Coral stays the accent of every palette.
 */`
  const source = [header, ...blocks, pine].join('\n\n') + '\n'
  const options = (await prettier.resolveConfig(OUTPUT)) ?? {}
  writeFileSync(OUTPUT, await prettier.format(source, { ...options, filepath: OUTPUT }))
  writeFileSync(MAIL_OUTPUT, mailColours(light))
}

if (import.meta.url === `file://${process.argv[1]}`) await main()
