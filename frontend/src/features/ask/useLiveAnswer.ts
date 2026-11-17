import { useCallback, useEffect, useRef, useState } from 'react'
import { isApiError } from '@/api/client'
import type { AskRequest, AskSource, AskTurn } from './api'
import { askStream, StreamBroken } from './stream'

/**
 * `searching` until the sources are known, `writing` while the text arrives,
 * then `stopped` (by the person) or `broken` (the stream ended early). A turn
 * that ends normally leaves the live state: the saved turn replaces it.
 */
export type LivePhase = 'searching' | 'writing' | 'stopped' | 'broken'

export interface LiveTurn {
  key: string
  question: string
  mode: 'answer' | 'sources_only'
  phase: LivePhase
  /** What was searched, once known. */
  query: string | null
  /** The numbered sources given to the model; null until they are known. */
  sources: AskSource[] | null
  text: string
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
        mode: request.mode ?? 'answer',
        phase: 'searching',
        query: null,
        sources: null,
        text: '',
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
              update(key, (live) => ({
                ...live,
                phase: 'writing',
                query: start.query,
                sources: start.sources,
              }))
            },
            onToken: (text) => {
              pending.current += text
              frame.current ??= requestAnimationFrame(flush)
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
