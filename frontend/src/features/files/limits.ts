/*
 * What one upload may hold. The server decides: these are its defaults, checked
 * here so that a refusal comes before the wait and names the file. When an
 * instance sets other limits the server's answer still explains what happened.
 */
export const MAX_FILES = 20
export const MAX_FILE_MB = 25
export const MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024

export type Refusal = 'tooLarge' | 'duplicate' | 'tooMany'

export interface Checked {
  accepted: File[]
  refused: { file: File; reason: Refusal }[]
}

/** The same name and size: picking a file twice adds it once. */
function sameFile(a: File, b: File): boolean {
  return a.name === b.name && a.size === b.size && a.lastModified === b.lastModified
}

/**
 * Sorts newly chosen files into those that join the ones already chosen and
 * those that are refused, with the reason of each.
 */
export function checkFiles(
  chosen: readonly File[],
  incoming: readonly File[],
  limits: { maxFiles: number; maxBytes: number } = {
    maxFiles: MAX_FILES,
    maxBytes: MAX_FILE_BYTES,
  },
): Checked {
  const accepted: File[] = []
  const refused: Checked['refused'] = []
  for (const file of incoming) {
    if ([...chosen, ...accepted].some((other) => sameFile(other, file))) {
      refused.push({ file, reason: 'duplicate' })
    } else if (file.size > limits.maxBytes) {
      refused.push({ file, reason: 'tooLarge' })
    } else if (chosen.length + accepted.length >= limits.maxFiles) {
      refused.push({ file, reason: 'tooMany' })
    } else {
      accepted.push(file)
    }
  }
  return { accepted, refused }
}

export type FileKind =
  'pdf' | 'docx' | 'markdown' | 'html' | 'csv' | 'text' | 'image' | 'archive' | 'other'

const BY_EXTENSION = new Map<string, FileKind>(
  Object.entries({
    pdf: 'pdf',
    docx: 'docx',
    md: 'markdown',
    markdown: 'markdown',
    html: 'html',
    htm: 'html',
    csv: 'csv',
    txt: 'text',
    text: 'text',
    png: 'image',
    jpg: 'image',
    jpeg: 'image',
    gif: 'image',
    webp: 'image',
    zip: 'archive',
  } satisfies Record<string, FileKind>),
)

/** What a file looks like from its name, before the server has read it. */
export function kindOfName(name: string): FileKind {
  const extension = name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : ''
  // A map, not an object: a name ending in `.constructor` is still just a file.
  return BY_EXTENSION.get(extension) ?? 'other'
}

/** Whether the server reads text from this kind of file. */
export function hasReadableText(kind: FileKind): boolean {
  return ['pdf', 'docx', 'markdown', 'html', 'csv', 'text'].includes(kind)
}
