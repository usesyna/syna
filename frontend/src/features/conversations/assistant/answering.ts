import { useEffect, useSyncExternalStore } from 'react'
import { useRealtime } from '@/api/RealtimeProvider'
import type { Message } from '../api'
import { asksSyna } from '../composer/syna'

/*
 * Questions to Syna waiting for their answer, by the id of the question
 * (backend messaging/assistant.py): `assistant.answering` when the job takes
 * one, `assistant.answered` when the reply is posted in the thread,
 * `assistant.limited` (to the asker only) when too many were asked. The asker's
 * own question shows at once, before the job takes it.
 */

// The server asks again for a question still waiting after a minute, every minute: past
// this, nobody is coming for it.
export const WAITING_MS = 3 * 60_000
// Past this the server closes a question stuck while being answered (`STALE_AFTER`).
export const ANSWERING_MS = 15 * 60_000

export type Phase = 'waiting' | 'answering' | 'late' | 'limited'

export interface Question {
  messageId: string
  conversationId: string
  /** The thread the answer goes to: the question's own, or the one it was asked in. */
  rootId: string
  phase: Phase
  /** Seconds before asking again is allowed, when limited. */
  retryAfter?: number
  /** The asker's own question, which "Ask again" sends once more. */
  body?: string
}

const questions = new Map<string, Question>()
const timers = new Map<string, ReturnType<typeof setTimeout>>()
// Answered already: a quick answer can arrive before the asker's own post has returned.
const settled = new Set<string>()
const listeners = new Set<() => void>()
let snapshot: Question[] = []

function changed() {
  snapshot = [...questions.values()]
  for (const listener of listeners) listener()
}

function put(question: Question) {
  clearTimeout(timers.get(question.messageId))
  timers.delete(question.messageId)
  questions.set(question.messageId, question)
  const wait =
    question.phase === 'waiting' ? WAITING_MS : question.phase === 'answering' ? ANSWERING_MS : null
  if (wait !== null) {
    timers.set(
      question.messageId,
      setTimeout(() => {
        const current = questions.get(question.messageId)
        if (current?.phase === question.phase) put({ ...current, phase: 'late' })
      }, wait),
    )
  }
  changed()
}

export function forget(messageId: string) {
  clearTimeout(timers.get(messageId))
  timers.delete(messageId)
  if (questions.delete(messageId)) changed()
}

/** The person just posted this message: when it asks Syna, its answer is awaited at once. */
export function expectAnswer(
  message: Pick<Message, 'id' | 'conversation_id' | 'thread_root_id' | 'mentions' | 'body'>,
) {
  if (!asksSyna(message.mentions) || settled.has(message.id)) return
  const known = questions.get(message.id)
  if (known) {
    // The job took it before the post returned: it is still the asker's own.
    if (known.body === undefined) put({ ...known, body: message.body ?? '' })
    return
  }
  put({
    messageId: message.id,
    conversationId: message.conversation_id,
    rootId: message.thread_root_id ?? message.id,
    phase: 'waiting',
    body: message.body ?? undefined,
  })
}

/** Keeps the questions in step with the realtime stream. Mounted once, by the conversation. */
export function useAssistantEvents() {
  useRealtime<{ conversation_id: string; message_id: string; thread_root_id: string }>(
    'assistant.answering',
    (data) => {
      const known = questions.get(data.message_id)
      put({
        ...known,
        messageId: data.message_id,
        conversationId: data.conversation_id,
        rootId: data.thread_root_id,
        phase: 'answering',
      })
    },
  )
  useRealtime<{ message_id: string }>('assistant.answered', (data) => {
    settled.add(data.message_id)
    forget(data.message_id)
  })
  useRealtime<{ conversation_id: string; message_id: string; retry_after: number }>(
    'assistant.limited',
    (data) => {
      const known = questions.get(data.message_id)
      put({
        ...known,
        messageId: data.message_id,
        conversationId: data.conversation_id,
        rootId: known?.rootId ?? data.message_id,
        phase: 'limited',
        retryAfter: data.retry_after,
      })
    },
  )
}

function useQuestions(): Question[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => snapshot,
  )
}

/** The questions whose answers go to this thread. */
export function useThreadQuestions(rootId: string): Question[] {
  return useQuestions().filter((question) => question.rootId === rootId)
}

/** The question this message asks, while its answer is awaited. */
export function useQuestion(messageId: string): Question | undefined {
  return useQuestions().find((question) => question.messageId === messageId)
}

// Threads already opened for their question: closing one keeps it closed.
const opened = new Set<string>()

/**
 * Opens the thread of a question the person just asked in this conversation, outside any
 * thread: the answer will be written there.
 */
export function useOpenAnswerThread(conversationId: string, open: (rootId: string) => void) {
  const all = useQuestions()
  useEffect(() => {
    for (const question of all) {
      if (
        question.conversationId === conversationId &&
        question.body !== undefined &&
        question.rootId === question.messageId &&
        (question.phase === 'waiting' || question.phase === 'answering') &&
        !opened.has(question.messageId)
      ) {
        opened.add(question.messageId)
        open(question.rootId)
      }
    }
  }, [all, conversationId, open])
}

/** For the tests: start again with nothing awaited. */
export function resetQuestions() {
  for (const timer of timers.values()) clearTimeout(timer)
  timers.clear()
  questions.clear()
  settled.clear()
  opened.clear()
  changed()
}
