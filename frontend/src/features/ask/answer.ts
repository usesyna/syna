/** Reading an answer: Markdown whose citations, like [1] or [2, 3], name its sources. */
import { itemLabel } from '@/features/memories/describe'
import type { AskSource } from './api'

export type Segment = { text: string } | { cite: number[] }

const CITATION = /\[\s*(\d{1,4}(?:\s*[,;]\s*\d{1,4})*)\s*\]/g

/** A line of text split into words and citations. Citations keep their numbers in order. */
export function segments(text: string): Segment[] {
  const parts: Segment[] = []
  let last = 0
  for (const match of text.matchAll(CITATION)) {
    const start = match.index
    // The space before a citation goes: the chip keeps its own small gap.
    const before = text.slice(last, start).replace(/\s+$/, '')
    if (before) parts.push({ text: before })
    const numbers = (match[1] ?? '').split(/[,;]/).map((number) => Number(number.trim()))
    parts.push({ cite: numbers })
    last = start + match[0].length
  }
  const rest = text.slice(last)
  if (rest) parts.push({ text: rest })
  return parts
}

/** The numbers an answer cites, in the order they first appear. */
export function citedNumbers(answer: string): number[] {
  const cited: number[] = []
  for (const match of answer.matchAll(CITATION)) {
    for (const number of (match[1] ?? '').split(/[,;]/)) {
      const value = Number(number.trim())
      if (!cited.includes(value)) cited.push(value)
    }
  }
  return cited
}

/**
 * What to call a source: its title, or for one without (a fact) the start of its own
 * text. Empty when there is neither: the caller says "Untitled".
 */
export function sourceTitle(source: Pick<AskSource, 'title' | 'excerpt'>): string {
  return itemLabel(source)
}

/**
 * The answer as plain text to paste elsewhere: the text with its citations,
 * then the numbered sources with a link to each when there is one.
 */
export function plainAnswer(
  answer: string,
  sources: AskSource[],
  linkOf: (source: AskSource) => string | null,
  labels: { sources: string; untitled: string },
): string {
  const listed = sources
    .filter((source) => source.state === 'available' && source.number !== null)
    .map((source) => {
      const link = linkOf(source)
      return `[${source.number}] ${sourceTitle(source) || labels.untitled}${link ? ` ${link}` : ''}`
    })
  return listed.length
    ? `${answer.trim()}\n\n${labels.sources}\n${listed.join('\n')}`
    : answer.trim()
}
