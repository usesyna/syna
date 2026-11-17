import { useSyncExternalStore } from 'react'

/*
 * What the app says to the person alone: the answer of a bot to a command that
 * nobody else sees, and the app's own replies to commands. Never stored on the
 * server and never part of the history: a reload clears them, and each one can be
 * dismissed.
 */

export interface Line {
  id: string
  conversationId: string
  threadRootId: string | null
  /** Who is speaking, such as a bot's name; empty for the app itself. */
  from: string
  body: string
  /** Gone by itself after this moment (a "waiting for the bot" line). */
  until?: number
  /** One action beside the text, such as "Send as a message". */
  action?: { label: string; run: () => void }
  tone?: 'note' | 'problem'
  /** The invocation it waits for: the answer replaces it. */
  invocationId?: string
}

let lines: Line[] = []
const listeners = new Set<() => void>()
let nextId = 1

function emit(next: Line[]) {
  lines = next
  for (const listener of listeners) listener()
}

export function addLine(line: Omit<Line, 'id'>): string {
  const id = `line-${nextId++}`
  const kept = line.invocationId
    ? lines.filter((item) => item.invocationId !== line.invocationId)
    : lines
  emit([...kept, { ...line, id }])
  if (line.until) setTimeout(() => dismissLine(id), Math.max(0, line.until - Date.now()))
  return id
}

export function dismissLine(id: string) {
  if (lines.some((line) => line.id === id)) emit(lines.filter((line) => line.id !== id))
}

/** Drops the line that waited for an answer. */
export function settleInvocation(invocationId: string) {
  if (lines.some((line) => line.invocationId === invocationId)) {
    emit(lines.filter((line) => line.invocationId !== invocationId))
  }
}

export function clearLines() {
  emit([])
}

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** The lines of one conversation, or of one of its threads. */
export function useLines(conversationId: string, threadRootId: string | null): Line[] {
  const all = useSyncExternalStore(
    subscribe,
    () => lines,
    () => lines,
  )
  return all.filter(
    (line) => line.conversationId === conversationId && line.threadRootId === threadRootId,
  )
}
