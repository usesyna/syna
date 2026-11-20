import { useCallback, useEffect, useRef, useState } from 'react'
import { isApiError } from '@/api/client'
import type { AskProposal, AskRequest, AskSource, AskTurn } from './api'
import { askStream, StreamBroken } from './stream'
import type { AskStart, AskToolEvent } from './stream'

/**
 * `searching` until the sources are known, `writing` while the text arrives,
 * then `stopped` (by the person) or `broken` (the stream ended early). A turn
 * that ends normally leaves the live state: the saved turn replaces it.
 */
export type LivePhase = 'searching' | 'writing' | 'stopped' | 'broken'

export interface LiveTurn {
  key: string
  question: string
  mode: AskTurn['mode']
  phase: LivePhase
  /** What was searched, once known. */
  query: string | null
  /** The numbered sources given to the model; null until they are known. */
  sources: AskSource[] | null
  text: string
  /** Agent mode: the tools called so far, in order; `outcome` is null while one runs. */
  steps: LiveStep[]
  /** Agent mode: the changes proposed so far. */
  proposals: AskProposal[]
}

export interface LiveStep {
  tool: string
  label: string
  outcome: string | null
}

/** The answer starts: what was searched, its sources and how it is answered. */
export function withStart(turn: LiveTurn, start: AskStart): LiveTurn {
  return {
    ...turn,
    phase: 'writing',
    query: start.query,
    sources: start.sources,
    mode: start.mode ?? turn.mode,
    // A second start (the model refused tools) begins the answer again.
    text: '',
    steps: [],
    proposals: [],
  }
}

/**
 * A tool starts or ends. What was written before a tool is a note of the model, not
 * the answer: the answer starts again after it.
 */
export function withTool(turn: LiveTurn, tool: AskToolEvent): LiveTurn {
  if (tool.phase === 'start') {
    return {
      ...turn,
      text: '',
      steps: [...turn.steps, { tool: tool.name, label: tool.label, outcome: null }],
    }
  }
  const index = turn.steps.findLastIndex((step) => step.tool === tool.name && !step.outcome)
  const ended = { tool: tool.name, label: tool.label, outcome: tool.outcome ?? 'ok' }
  return {
    ...turn,
    steps:
      index === -1
        ? [...turn.steps, ended]
        : turn.steps.map((step, at) => (at === index ? ended : step)),
  }
}

/** Content newly given to the model, with the numbers the answer cites. */
export function withSources(turn: LiveTurn, sources: AskSource[]): LiveTurn {
  const known = new Set((turn.sources ?? []).map((source) => source.number))
  return {
    ...turn,
    sources: [
      ...(turn.sources ?? []),
      ...sources.filter((source) => source.number === null || !known.has(source.number)),
    ],
  }
}

/** A change proposed for the person to confirm; the same one again replaces it. */
export function withProposal(turn: LiveTurn, proposal: AskProposal): LiveTurn {
  const known = turn.proposals.some((item) => item.id === proposal.id)
  return {
    ...turn,
    proposals: known
      ? turn.proposals.map((item) => (item.id === proposal.id ? proposal : item))
      : [...turn.proposals, proposal],
  }
}

/** Something that kept the question from being asked: it goes back to the composer. */
export type AskNotice = { kind: 'rate'; until: number } | { kind: 'error'; error: unknown }

interface Options {
  /** The saved turn: put it where the conversation is shown, in the same tick. */
  onResult: (turn: AskTurn, live: LiveTurn, request: AskRequest) => void
  /** The question could not be asked: give it back to the person. */
  onRestore: (question: string) => void
}

let nextKey = 1

/** One question at a time, followed as it is answered. */
export function useLiveAnswer({ onResult, onRestore }: Options) {
  const [live, setLive] = useState<LiveTurn | null>(null)
  const [notice, setNotice] = useState<AskNotice | null>(null)
  const current = useRef<{ key: string; abort: AbortController } | null>(null)
  const callbacks = useRef({ onResult, onRestore })
  useEffect(() => {
    callbacks.current = { onResult, onRestore }
  })

  // Text arrives in many small pieces: it is shown once per frame, not once per piece.
  const pending = useRef('')
  const frame = useRef<number | null>(null)
  const cancelFrame = () => {
    if (frame.current !== null) cancelAnimationFrame(frame.current)
    frame.current = null
  }

  /** Changes the live turn only while it is still the one being followed. */
  const update = useCallback((key: string, change: (turn: LiveTurn) => LiveTurn) => {
    setLive((turn) => (turn && turn.key === key ? change(turn) : turn))
  }, [])

  useEffect(
    () => () => {
      current.current?.abort.abort()
      if (frame.current !== null) cancelAnimationFrame(frame.current)
    },
    [],
  )

  const ask = useCallback(
    async (request: AskRequest) => {
      if (current.current) return
      const key = `live-${nextKey++}`
      const abort = new AbortController()
      current.current = { key, abort }
      const mine = () => current.current?.key === key
      setNotice(null)
      pending.current = ''
      const turn: LiveTurn = {
        key,
        question: request.question,
        mode: request.mode === 'sources_only' ? 'sources_only' : 'answer',
        phase: 'searching',
        query: null,
        sources: null,
        text: '',
        steps: [],
        proposals: [],
      }
      setLive(turn)
      let started = false
      let query: string | null = null
      const flush = () => {
        frame.current = null
        const text = pending.current
        pending.current = ''
        if (text && mine()) update(key, (live) => ({ ...live, text: live.text + text }))
      }
      try {
        const result = await askStream(
          request,
          {
            onStart: (start) => {
              started = true
              query = start.query
              if (!mine()) return
              cancelFrame()
              pending.current = ''
              update(key, (live) => withStart(live, start))
            },
            onToken: (text) => {
              pending.current += text
              frame.current ??= requestAnimationFrame(flush)
            },
            onTool: (tool) => {
              if (!mine()) return
              if (tool.phase === 'start') {
                cancelFrame()
                pending.current = ''
              }
              update(key, (live) => withTool(live, tool))
            },
            onSources: (sources) => {
              if (mine()) update(key, (live) => withSources(live, sources))
            },
            onProposal: (proposal) => {
              if (mine()) update(key, (live) => withProposal(live, proposal))
            },
          },
          abort.signal,
        )
        cancelFrame()
        pending.current = ''
        if (!mine()) return
        current.current = null
        // Cleared first: the saved turn takes its place in the same render.
        setLive(null)
        callbacks.current.onResult(result, { ...turn, query }, request)
      } catch (error) {
        cancelFrame()
        const rest = pending.current
        pending.current = ''
        if (!mine()) return
        current.current = null
        if (abort.signal.aborted) {
          update(key, (live) => ({ ...live, phase: 'stopped', text: live.text + rest }))
        } else if (error instanceof StreamBroken || started) {
          update(key, (live) => ({ ...live, phase: 'broken', text: live.text + rest }))
        } else {
          // Refused before anything started: nothing to show in the thread.
          setLive(null)
          callbacks.current.onRestore(request.question)
          setNotice(
            isApiError(error, 429)
              ? { kind: 'rate', until: Date.now() + (error.retryAfter ?? 60) * 1000 }
              : { kind: 'error', error },
          )
        }
      }
    },
    [update],
  )

  /** Stops the answer being written; what arrived stays, marked as stopped. */
  const stop = useCallback(() => current.current?.abort.abort(), [])

  /** Forgets the live turn, stopping it first: another conversation is opened. */
  const reset = useCallback(() => {
    const running = current.current
    current.current = null
    running?.abort.abort()
    cancelFrame()
    pending.current = ''
    setLive(null)
  }, [])

  const clearNotice = useCallback(() => setNotice(null), [])

  const busy = live !== null && (live.phase === 'searching' || live.phase === 'writing')
  return { live, notice, busy, ask, stop, reset, clearNotice }
}
