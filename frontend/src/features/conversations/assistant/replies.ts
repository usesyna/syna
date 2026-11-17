/*
 * What Syna wrote in a conversation, read back so that each reader sees it in
 * their language. Every outcome but `answered` is a fixed English sentence
 * (backend messaging/assistant.py, `REPLIES`) which the server lets clients
 * translate; an answer ends with its numbered sources, `[[memory:<id>]]` each.
 */

export type Outcome =
  | 'not_covered'
  | 'sources_only'
  | 'no_model'
  | 'provider_error'
  | 'over_budget'
  | 'no_responder'
  | 'empty'
  | 'above_ceiling'
  | 'sources_changed'

// Exactly as the server writes them.
const FIXED: Record<Exclude<Outcome, 'sources_only'>, string> = {
  not_covered:
    'I could not find anything about this in what everyone in this conversation can access, so I would rather not guess.',
  no_model:
    'I cannot answer yet: no language model is set up for this workspace. An admin can add one in the workspace settings, under Models.',
  provider_error: 'I could not reach the language model just now. Please ask again in a moment.',
  over_budget:
    'I have answered as many questions as this workspace allows for today. Please ask again tomorrow.',
  no_responder: 'Answers are not available on this server yet.',
  empty: 'What would you like to know? Mention me together with your question.',
  above_ceiling:
    'I cannot answer in this conversation: its confidentiality level is above what this workspace allows to be sent to a language model.',
  sources_changed:
    'I cannot answer in this conversation: who reads it, or what they can access, changed while I was answering. Please ask again.',
}
const SOURCES_ONLY = 'I could not write an answer, but these sources look relevant:'
const SOURCES_HEADING = '\n\nSources:\n'

export interface Source {
  number: number
  itemId: string
}

export type Reply =
  | { outcome: 'answered'; text: string; sources: Source[] }
  | { outcome: 'sources_only'; sources: Source[] }
  | { outcome: Exclude<Outcome, 'sources_only'> }
  /** Something else (an older wording, a future one): shown as it was written. */
  | { outcome: null }

const LISTED = /^(\d{1,3})\. \[\[memory:([0-9a-fA-F-]{36})\]\]$/

function listing(text: string): Source[] | null {
  const sources: Source[] = []
  for (const line of text.split('\n')) {
    const match = LISTED.exec(line.trim())
    if (!match) return null
    sources.push({ number: Number(match[1]), itemId: match[2]!.toLowerCase() })
  }
  return sources
}

export function readReply(body: string): Reply {
  const text = body.trim()
  for (const [outcome, sentence] of Object.entries(FIXED)) {
    if (text === sentence) return { outcome: outcome as Exclude<Outcome, 'sources_only'> }
  }
  if (text.startsWith(`${SOURCES_ONLY}\n\n`)) {
    const sources = listing(text.slice(SOURCES_ONLY.length + 2))
    if (sources?.length) return { outcome: 'sources_only', sources }
  }
  const at = text.lastIndexOf(SOURCES_HEADING)
  if (at > 0) {
    const sources = listing(text.slice(at + SOURCES_HEADING.length))
    if (sources?.length) return { outcome: 'answered', text: text.slice(0, at), sources }
  }
  return { outcome: null }
}

const CITED = /\[\[memory:([0-9a-fA-F-]{36})\]\]/g

/**
 * The answer with each citation as its number, a link `[n](syna:source/<id>)` that the
 * message body draws as a small chip; a citation without a number keeps its own chip.
 */
export function numberCitations(text: string, sources: Source[]): string {
  const numbers = new Map(sources.map((source) => [source.itemId, source.number]))
  return text.replace(CITED, (whole, id: string) => {
    const number = numbers.get(id.toLowerCase())
    return number === undefined ? whole : `[${number}](syna:source/${id.toLowerCase()})`
  })
}
