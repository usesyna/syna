import { exportToBlob, exportToSvg, getNonDeletedElements } from '@excalidraw/excalidraw'
import type { ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'

// The server keeps previews up to 512 KiB.
const PREVIEW_MAX_BYTES = 500 * 1024
const PREVIEW_SIZES = [640, 400]
const EMPTY_PREVIEW =
  '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="3" viewBox="0 0 4 3"/>'

function sceneOf(excalidraw: ExcalidrawImperativeAPI) {
  return {
    elements: getNonDeletedElements(excalidraw.getSceneElements()),
    files: excalidraw.getFiles(),
    background: excalidraw.getAppState().viewBackgroundColor,
  }
}

/** A small picture of the board for lists, always light, under the size the server accepts. */
export async function previewOf(excalidraw: ExcalidrawImperativeAPI): Promise<Blob | null> {
  const { elements, files, background } = sceneOf(excalidraw)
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
        viewBackgroundColor: background,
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
): Promise<Blob | null> {
  const { elements, files, background } = sceneOf(excalidraw)
  if (elements.length === 0) return null
  const appState = {
    exportBackground: true,
    viewBackgroundColor: background,
    exportWithDarkMode: false,
    exportScale: 2,
  }
  if (kind === 'png') {
    return exportToBlob({ elements, files, appState, mimeType: 'image/png', exportPadding: 24 })
  }
  const svg = await exportToSvg({ elements, files, appState, exportPadding: 24 })
  return new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' })
}

/** Saves a file on this person's computer. */
export function download(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
