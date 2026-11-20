import iconSource from '../../public/icon.svg?raw'

// The colours of public/icon.svg: the tile, the mark and the green node.
const PINE_TILE = '#17221e'
const PINE_MARK = '#e3ece6'
const PINE_NODE = '#74d1b5'

const DEFAULT_ICON = '/icon.svg'

/** The mark colours of a palette, read from its dark tokens (the icon is always the dark mark). */
function markColours(palette: string): { tile: string; mark: string; node: string } | null {
  const probe = document.createElement('div')
  probe.hidden = true
  probe.dataset.palettePreview = palette
  probe.dataset.theme = 'dark'
  document.body.append(probe)
  const style = getComputedStyle(probe)
  const tile = style.getPropertyValue('--color-mark-tile').trim()
  const mark = style.getPropertyValue('--color-on-mark-tile').trim()
  const node = style.getPropertyValue('--color-secondary-text').trim()
  probe.remove()
  return tile && mark && node ? { tile, mark, node } : null
}

/**
 * Tints the favicon with the palette: the icon of the app with the tile, the mark and
 * the green node in the colours of the palette. Pine, or a palette it cannot read, keeps
 * the static icon. The installed app icons stay as they are.
 */
export function applyFavicon(palette: string, pine: boolean): void {
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) return
  const colours = pine ? null : markColours(palette)
  if (!colours) {
    link.href = DEFAULT_ICON
    return
  }
  const svg = iconSource
    .replaceAll(PINE_TILE, colours.tile)
    .replaceAll(PINE_MARK, colours.mark)
    .replaceAll(PINE_NODE, colours.node)
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}
