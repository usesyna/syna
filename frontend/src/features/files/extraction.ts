import type { TFunction } from 'i18next'
import type { Schemas } from '@/api/client'

export type MemoryFile = Schemas['MemoryFileOut']
export type ExtractionState = Schemas['FileExtraction']['state']

/** Whether the text of the file is still being read: the state to poll on. */
export function isPending(state: ExtractionState | undefined): boolean {
  return state === 'queued' || state === 'scanning'
}

/** Milliseconds to wait before asking again: quick at first, then calmer, never above 8 s. */
export function pollDelay(attempt: number): number {
  return Math.min(8000, Math.round(1000 * 1.5 ** Math.max(0, attempt)))
}

type Translate = TFunction<'files'>

const SCANS_OFF = /^Scans and photos are not read here/

// The sentences the server uses for the reason, mapped to the person's language.
const KNOWN_DETAILS: [RegExp, (match: RegExpExecArray, t: Translate) => string][] = [
  [/^Text cannot be extracted from this type of file$/, (_, t) => t('reason.type')],
  [/^Text is extracted from files up to (\d+) MB$/, (m, t) => t('reason.size', { mb: m[1] })],
  [/^The file could not be read: it may be damaged$/, (_, t) => t('reason.damaged')],
  [/^The stored file is missing$/, (_, t) => t('reason.missing')],
  [/^The file is nested too deeply to be read$/, (_, t) => t('reason.nested')],
  [/^The PDF is protected by a password$/, (_, t) => t('reason.password')],
  [
    /^The PDF has (\d+) pages; the limit is (\d+)$/,
    (m, t) => t('reason.pages', { count: Number(m[1]), limit: Number(m[2]) }),
  ],
  [/^The Word file contains too many parts$/, (_, t) => t('reason.wordParts')],
  [/^The Word file is too large once unpacked$/, (_, t) => t('reason.wordLarge')],
  [/^The Word file is compressed suspiciously: it was not opened$/, (_, t) => t('reason.wordZip')],
  [/^No text found: the PDF may be a scan$/, (_, t) => t('reason.scan')],
  [/^No text found: the file is a scan or a photo$/, (_, t) => t('reason.scanEmpty')],
  [
    /^Scans and photos are not read here: (Tesseract|it is turned off)/,
    (_, t) => t('reason.scanOff'),
  ],
  [
    /^(\d+) scanned pages were not read: /,
    (m, t) => t('reason.scannedOff', { count: Number(m[1]) }),
  ],
  [
    /^(\d+) of (\d+) scanned pages could not be read$/,
    (m, t) => t('reason.scannedUnread', { count: Number(m[1]), total: Number(m[2]) }),
  ],
  [
    /^The file has (\d+) scanned pages: only the first (\d+) were read$/,
    (m, t) => t('reason.scannedLimit', { total: Number(m[1]), count: Number(m[2]) }),
  ],
  [
    /^The image is too large: the limit is (\d+) million pixels$/,
    (m, t) => t('reason.imageLarge', { limit: m[1] }),
  ],
  [
    /^The image has (\d+) pages; the limit is (\d+)$/,
    (m, t) => t('reason.imagePages', { count: Number(m[1]), limit: Number(m[2]) }),
  ],
  [/^No text found in the file$/, (_, t) => t('reason.empty')],
  [/^Extracting the text took too long: the file is too complex$/, (_, t) => t('reason.tooSlow')],
  [
    /^Extracting the text needs too much memory: the file is too complex$/,
    (_, t) => t('reason.tooMuchMemory'),
  ],
]

// Added to the reason when a new try went worse than the one before.
const KEPT = '. The text read before was kept'

/** The server's reason in the person's language; an unknown one is shown as it came. */
export function reasonText(detail: string | null | undefined, t: Translate): string | null {
  if (!detail) return null
  if (detail.endsWith(KEPT)) {
    const why = reasonText(detail.slice(0, -KEPT.length), t)
    return `${why} ${t('reason.kept')}`
  }
  for (const [pattern, say] of KNOWN_DETAILS) {
    const match = pattern.exec(detail)
    if (match) return say(match, t)
  }
  return detail
}

export interface ExtractionNote {
  /** One short phrase for the state: "Text ready", "No text found". */
  label: string
  /** What happened and what to do about it; null when all is well. */
  help: string | null
  tone: 'neutral' | 'success' | 'warning' | 'danger'
}

/** What to say about the text of a file: the state, why, and what to do next. */
export function describeExtraction(file: MemoryFile, t: Translate): ExtractionNote {
  const { state, detail, truncated, scanned_pages } = file.extraction
  const reason = reasonText(detail, t)
  switch (state) {
    case 'queued':
      return { label: t('extraction.queued'), help: t('extraction.queuedHelp'), tone: 'neutral' }
    case 'scanning':
      return {
        label: t('extraction.scanning'),
        help: t('extraction.scanningHelp'),
        tone: 'neutral',
      }
    case 'done': {
      const missing = [reason, truncated ? t('extraction.truncatedHelp') : null].filter(Boolean)
      const scan = scanned_pages ? t('extraction.fromScanHelp') : null
      return {
        label: scanned_pages ? t('extraction.fromScan') : t('extraction.done'),
        help: [...missing, scan].filter(Boolean).join(' ') || null,
        tone: missing.length ? 'warning' : 'success',
      }
    }
    case 'no_text':
      return {
        label: t('extraction.noText'),
        help: [reason, t('extraction.noTextHelp')].filter(Boolean).join(' '),
        // Most images are pictures: nothing is wrong with them.
        tone: file.file_type === 'image' ? 'neutral' : 'warning',
      }
    case 'unsupported':
      return {
        label: t('extraction.unsupported'),
        help: t('extraction.unsupportedHelp'),
        tone: 'neutral',
      }
    case 'too_large':
      return {
        label: t('extraction.tooLarge'),
        help: [reason, t('extraction.tooLargeHelp')].filter(Boolean).join(' '),
        tone: 'warning',
      }
    case 'failed':
      return {
        label: t('extraction.failed'),
        help: [reason, t('extraction.failedHelp')].filter(Boolean).join(' '),
        tone: 'danger',
      }
  }
}

/** Whether reading the text again can change the outcome: a hiccup, a raised limit, or scanned
 * pages left out. */
export function canRetry({ state, detail }: MemoryFile['extraction']): boolean {
  if (state === 'done') return detail !== null
  return state === 'failed' || state === 'too_large' || SCANS_OFF.test(detail ?? '')
}
