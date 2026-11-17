import { cn } from '@/lib/cn'
import type { SearchHit } from './api'

export const markClasses =
  'rounded-[0.2em] bg-secondary-soft px-[0.15em] font-medium text-secondary-text [box-decoration-break:clone]'

type Part = SearchHit['snippet'][number]

// Markdown that reads as noise in a passage: links keep their text, marks go.
const LINK = /!?\[([^\]\n]*)\]\([^)\s]*\)/g
const MARKS = /\*\*|__|~~|`+|^#{1,6}\s|<[^>\n]*>/gm

/**
 * The passage without Markdown syntax, keeping which characters matched. The
 * syntax can straddle the parts (a matched word inside a link), so the parts
 * are joined, cleaned as one text, then split again.
 */
export function cleanSnippet(parts: Part[]): Part[] {
  const text = parts.map((part) => part.text).join('')
  const matched: boolean[] = parts.flatMap((part) => [...part.text].map(() => part.match))
  const chars = [...text]
  const keep = chars.map(() => true)
  // Code points, not UTF-16 units, so the flags stay aligned with the characters.
  const index = (offset: number) => [...text.slice(0, offset)].length
  const drop = (from: number, to: number) => {
    for (let i = index(from); i < index(to); i++) keep[i] = false
  }
  for (const found of text.matchAll(LINK)) {
    const start = found.index
    const label = found[1] ?? ''
    const labelStart = start + found[0].indexOf('[') + 1
    drop(start, labelStart)
    drop(labelStart + label.length, start + found[0].length)
  }
  for (const found of text.matchAll(MARKS)) drop(found.index, found.index + found[0].length)

  const cleaned: Part[] = []
  chars.forEach((char, i) => {
    if (!keep[i]) return
    const match = matched[i] ?? false
    const last = cleaned.at(-1)
    if (last && last.match === match) last.text += char
    else cleaned.push({ text: char, match })
  })
  return cleaned
}

/** The best passage of a result, with the words that matched emphasised. Text only, never HTML. */
export function Snippet({
  parts,
  id,
  className,
}: {
  parts: Part[]
  id?: string
  className?: string
}) {
  if (!parts.length) return null
  return (
    <p id={id} className={cn('line-clamp-2 text-sm text-fg-muted', className)}>
      {cleanSnippet(parts).map((part, index) =>
        part.match ? (
          <mark key={index} className={markClasses}>
            {part.text}
          </mark>
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </p>
  )
}

const fold = (value: string) => value.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase()

/** The words of a query worth emphasising in a title: no operators, no quotes. */
export function queryWords(query: string): string[] {
  return query
    .split(/\s+/)
    .filter((word) => word && !word.startsWith('-') && fold(word) !== 'or')
    .map((word) => fold(word.replace(/^"+|"+$/g, '')))
    .filter((word) => word.length > 1)
}

/** Splits a title into parts, marking the words that start like a word of the query. */
export function titleParts(title: string, words: string[]): { text: string; match: boolean }[] {
  if (!words.length) return [{ text: title, match: false }]
  return title
    .split(/(\s+)/)
    .filter(Boolean)
    .map((text) => ({
      text,
      match: /\S/.test(text) && words.some((word) => fold(text).startsWith(word)),
    }))
}

export function HighlightedTitle({ title, words }: { title: string; words: string[] }) {
  return (
    <>
      {titleParts(title, words).map((part, index) =>
        part.match ? (
          <mark
            key={index}
            className="bg-transparent text-inherit underline decoration-secondary decoration-2 underline-offset-[0.2em]"
          >
            {part.text}
          </mark>
        ) : (
          part.text
        ),
      )}
    </>
  )
}
