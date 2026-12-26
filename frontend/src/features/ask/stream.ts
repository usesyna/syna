import { api, unwrap } from '@/api/client'
import type { AskProposal, AskRequest, AskSource, AskTurn, ShownRows } from './api'

export interface SseEvent {
  event: string
  data: string
}

/**
 * Reads server-sent events from a stream of text chunks. Chunks may split an
 * event anywhere; an event ends at a blank line.
 */
export async function* parseSse(chunks: AsyncIterable<string>): AsyncGenerator<SseEvent> {
  let buffer = ''
  for await (const chunk of chunks) {
    buffer += chunk.replace(/\r\n?/g, '\n')
    let end = buffer.indexOf('\n\n')
    while (end !== -1) {
      const block = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      const parsed = parseBlock(block)
      if (parsed) yield parsed
      end = buffer.indexOf('\n\n')
    }
  }
  const last = parseBlock(buffer)
  if (last) yield last
}

function parseBlock(block: string): SseEvent | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  return data.length ? { event, data: data.join('\n') } : null
}

async function* textChunks(body: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      yield decoder.decode(value, { stream: true })
    }
  } finally {
    reader.releaseLock()
  }
}

/**
 * The first event identifies the turn and conversation and gives the search and sources.
 * In agent mode it has no sources yet; a second `start` in answer mode follows when the
 * model refused tools.
 */
export interface AskStart {
  query: string
  sources: AskSource[]
  mode?: AskTurn['mode']
  conversation_id?: string
  turn_id?: string
}

/** Agent mode: a tool starts or ends. Never what it read. */
export interface AskToolEvent {
  name: string
  phase: 'start' | 'end'
  /** What the tool does, in a few words (English). */
  label: string
  /** `end` only: `ok`, `proposed`, `left_out`, `limit` or the code of a refusal. */
  outcome?: string | null
}

export interface AskHandlers {
  onStart: (start: AskStart) => void
  onToken: (text: string) => void
  /** Agent mode: a tool starts or ends. */
  onTool?: (tool: AskToolEvent) => void
  /** Agent mode: content newly given to the model, numbered for the citations. */
  onSources?: (sources: AskSource[]) => void
  /** Agent mode: a change proposed for the person to confirm or discard. */
  onProposal?: (proposal: AskProposal) => void
  /** Asked from a database: rows to show in its table. */
  onView?: (view: ShownRows) => void
}

/**
 * Hands one event of the stream to its handler. Returns the saved turn for `result`,
 * throws StreamBroken for `error`; unknown events are ignored.
 */
export function dispatchEvent(
  { event, data }: SseEvent,
  handlers: AskHandlers,
): AskTurn | undefined {
  switch (event) {
    case 'start':
      handlers.onStart(JSON.parse(data) as AskStart)
      return
    case 'token':
      handlers.onToken((JSON.parse(data) as { text: string }).text)
      return
    case 'tool':
      handlers.onTool?.(JSON.parse(data) as AskToolEvent)
      return
    case 'source':
      handlers.onSources?.((JSON.parse(data) as { sources: AskSource[] }).sources)
      return
    case 'proposal':
      handlers.onProposal?.(JSON.parse(data) as AskProposal)
      return
    case 'view':
      handlers.onView?.(JSON.parse(data) as ShownRows)
      return
    case 'result':
      return JSON.parse(data) as AskTurn
    case 'error':
      throw new StreamBroken(true)
  }
}

/** The stream ended without its result: the connection broke, or Syna failed. */
export class StreamBroken extends Error {
  /** True when Syna said it failed (`error` event), false when the stream just stopped. */
  readonly reported: boolean
  constructor(reported: boolean) {
    super(reported ? 'The answer could not be completed' : 'The answer stream broke')
    this.name = 'StreamBroken'
    this.reported = reported
  }
}

/**
 * Asks a question and follows the answer as it is written. Resolves with the
 * saved turn, which is authoritative. Errors before the stream (rate limit,
 * scope) reject with an ApiError; a stream that ends early with StreamBroken;
 * a stop with the AbortError of the signal.
 */
export async function askStream(
  body: AskRequest,
  handlers: AskHandlers,
  signal: AbortSignal,
): Promise<AskTurn> {
  const stream = await unwrap(
    api.POST('/api/v1/ask/stream', { body, parseAs: 'stream', signal }),
  ).catch((error: unknown) => {
    if (signal.aborted) throw signal.reason
    throw error
  })
  if (!stream) throw new StreamBroken(false)
  try {
    for await (const event of parseSse(textChunks(stream as ReadableStream<Uint8Array>))) {
      const result = dispatchEvent(event, handlers)
      if (result) return result
    }
  } catch (error) {
    if (signal.aborted) throw signal.reason
    if (error instanceof StreamBroken) throw error
    throw new StreamBroken(false)
  }
  throw new StreamBroken(false)
}
