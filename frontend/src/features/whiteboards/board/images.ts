import { exportToBlob, exportToSvg } from '@excalidraw/excalidraw'
import type { NonDeletedExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type { BinaryFiles, ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'
import type { CardKind } from '../cards/links'
import { withNeutralCards } from '../cards/elements'
import { PAPER } from './canvasColor'

/** The name a picture gives a card in place of its title: anyone may see a picture. */
export type KindName = (kind: CardKind) => string

// The server keeps previews up to 512 KiB.
const PREVIEW_MAX_BYTES = 500 * 1024
const PREVIEW_SIZES = [1600, 1000, 640]
const EMPTY_PREVIEW =
  '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="3" viewBox="0 0 4 3"/>'

/** A picture of the board for lists and pages, always light, under the size the server accepts. */
export async function previewOf(
  sceneElements: readonly NonDeletedExcalidrawElement[],
  files: BinaryFiles,
  kindName: KindName,
): Promise<Blob | null> {
  // Reference cards stay out: their place and size would show on a shared picture.
  const elements = withNeutralCards(
    sceneElements.filter((element) => element.type !== 'embeddable'),
    kindName,
  )
  if (elements.length === 0) return new Blob([EMPTY_PREVIEW], { type: 'image/svg+xml' })
  for (const size of PREVIEW_SIZES) {
    const blob = await exportToBlob({
      elements,
      files,
      maxWidthOrHeight: size,
      mimeType: 'image/png',
      exportPadding: 16,
      appState: {
        exportBackground: true,
        viewBackgroundColor: PAPER,
        exportWithDarkMode: false,
      },
    })
    if (blob.size <= PREVIEW_MAX_BYTES) return blob
  }
  return null
}

/** The whole board as a PNG at twice its size, or as an SVG; null when it is empty. */
export async function exportImage(
  excalidraw: ExcalidrawImperativeAPI,
  kind: 'png' | 'svg',
  kindName: KindName,
): Promise<Blob | null> {
  const elements = withNeutralCards(excalidraw.getSceneElements(), kindName)
  if (elements.length === 0) return null
  const files = excalidraw.getFiles()
  const appState = {
    exportBackground: true,
    viewBackgroundColor: PAPER,
    exportWithDarkMode: false,
    exportScale: 2,
  }
  if (kind === 'png') {
    return exportToBlob({ elements, files, appState, mimeType: 'image/png', exportPadding: 24 })
  }
  const svg = await exportToSvg({ elements, files, appState, exportPadding: 24 })
  return new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' })
}
