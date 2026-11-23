import { AnnotationMode, GlobalWorkerOptions, getDocument } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

/** Draws the first page at thumbnail resolution, then releases the worker and document. */
export async function drawPdfThumbnail(
  url: string,
  canvas: HTMLCanvasElement,
  signal: AbortSignal,
  onPageCount: (count: number) => void,
) {
  signal.throwIfAborted()
  const assets = new URL(`${import.meta.env.BASE_URL}pdf-assets/`, window.location.origin)
  const document = getDocument({
    url,
    withCredentials: true,
    cMapUrl: new URL('cmaps/', assets).href,
    standardFontDataUrl: new URL('standard_fonts/', assets).href,
    wasmUrl: new URL('wasm/', assets).href,
    iccUrl: new URL('iccs/', assets).href,
  })
  const destroy = () => document.destroy().catch(() => {})
  signal.addEventListener('abort', destroy, { once: true })
  try {
    const pdf = await document.promise
    signal.throwIfAborted()
    onPageCount(pdf.numPages)
    const page = await pdf.getPage(1)
    signal.throwIfAborted()
    const original = page.getViewport({ scale: 1 })
    const viewport = page.getViewport({ scale: 240 / Math.max(original.width, original.height) })
    canvas.width = Math.ceil(viewport.width)
    canvas.height = Math.ceil(viewport.height)
    await page.render({ canvas, viewport, annotationMode: AnnotationMode.DISABLE }).promise
  } finally {
    signal.removeEventListener('abort', destroy)
    if (!signal.aborted) await destroy()
  }
}
