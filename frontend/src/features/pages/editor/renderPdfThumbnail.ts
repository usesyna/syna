import { AnnotationMode, GlobalWorkerOptions, getDocument } from 'pdfjs-dist'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

export function loadPdf(url: string, signal: AbortSignal) {
  signal.throwIfAborted()
  const assets = new URL(`${import.meta.env.BASE_URL}pdf-assets/`, window.location.origin)
  const loading = getDocument({
    url,
    withCredentials: true,
    cMapUrl: new URL('cmaps/', assets).href,
    standardFontDataUrl: new URL('standard_fonts/', assets).href,
    wasmUrl: new URL('wasm/', assets).href,
    iccUrl: new URL('iccs/', assets).href,
  })
  signal.addEventListener('abort', () => void loading.destroy().catch(() => {}), { once: true })
  return loading.promise
}

export async function drawPdfPage(
  pdf: PDFDocumentProxy,
  pageNumber: number,
  pixelWidth: number,
  signal: AbortSignal,
  onRatio: (ratio: number) => void,
) {
  const page = await pdf.getPage(pageNumber)
  signal.throwIfAborted()
  const { width, height } = page.getViewport({ scale: 1 })
  onRatio(height / width)
  // Bound allocation for large zoom levels, high-density displays and unusually tall PDFs.
  const scale = Math.min(pixelWidth / width, Math.sqrt(8_000_000 / (width * height)))
  const viewport = page.getViewport({ scale })
  const canvas = document.createElement('canvas')
  canvas.width = Math.ceil(viewport.width)
  canvas.height = Math.ceil(viewport.height)
  const render = page.render({ canvas, viewport, annotationMode: AnnotationMode.DISABLE })
  const cancel = () => render.cancel()
  signal.addEventListener('abort', cancel, { once: true })
  try {
    await render.promise
    return canvas
  } finally {
    signal.removeEventListener('abort', cancel)
  }
}
