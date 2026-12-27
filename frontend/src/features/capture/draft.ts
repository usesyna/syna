import type { Capture, CaptureDraft } from './api'

/** The sizes the API accepts for each field of a capture. */
export const LIMITS = { url: 2048, title: 500, text: 50_000, note: 10_000 } as const

/** The files of one capture (backend limits.CAPTURE_FILES). */
export const MAX_FILES = 10

/** The megabytes of its files together (backend limits.CAPTURE_TOTAL_MB); one always passes. */
const TOTAL_MB = 100

/** How many bytes the files of one capture may have together, where one may have `one`. */
export const totalLimit = (one: number) => Math.max(TOTAL_MB * 2 ** 20, one)

export const sizeOf = (files: { size: number }[]) =>
  files.reduce((total, file) => total + file.size, 0)

type Fields = Record<keyof typeof LIMITS, string>

/** A capture needs at least one of its four fields: the others may stay empty. */
export function hasContent(fields: Fields): boolean {
  return Object.values(fields).some((value) => value.trim() !== '')
}

/** The request body: blank fields are left out, and a bare address gets its scheme. */
export function toBody(fields: Fields): CaptureDraft {
  const body: CaptureDraft = {}
  const url = fields.url.trim()
  if (url) body.url = /^[a-z][a-z0-9+.-]*:/i.test(url) ? url : `https://${url}`
  if (fields.title.trim()) body.title = fields.title.trim()
  if (fields.text.trim()) body.text = fields.text
  if (fields.note.trim()) body.note = fields.note
  return body
}

/** "example.com" for a link, without the scheme, "www." or the path. */
export function hostOf(url: string | null): string | null {
  if (!url) return null
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return null
  }
}

/** What a capture is called in the list: its title, else its page, address, words or file. */
export function captureName(
  capture: Pick<Capture, 'title' | 'page_title' | 'url' | 'excerpt' | 'note' | 'files'>,
) {
  const named = capture.title?.trim() || capture.page_title?.trim()
  if (named) return named
  const said = capture.excerpt || capture.note?.trim().split('\n')[0] || ''
  return hostOf(capture.url) ?? capture.url ?? (said.slice(0, 80) || (capture.files[0]?.name ?? ''))
}
