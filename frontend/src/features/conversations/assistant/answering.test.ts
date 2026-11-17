import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { WAITING_MS, expectAnswer, forget, resetQuestions, useThreadQuestions } from './answering'

const question = {
  id: 'q1',
  conversation_id: 'c1',
  thread_root_id: null,
  body: '[[syna]] when does 3.0 ship?',
  mentions: [{ type: 'syna' as const, id: null }],
}

describe('questions to Syna', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => {
    resetQuestions()
    vi.useRealTimers()
  })

  it('awaits the answer of the asker at once, in the thread of the question', () => {
    const { result } = renderHook(() => useThreadQuestions('q1'))
    act(() => expectAnswer(question))
    expect(result.current).toEqual([
      expect.objectContaining({ messageId: 'q1', rootId: 'q1', phase: 'waiting' }),
    ])
  })

  it('in a thread, awaits it in that thread', () => {
    const { result } = renderHook(() => useThreadQuestions('root'))
    act(() => expectAnswer({ ...question, thread_root_id: 'root' }))
    expect(result.current[0]?.rootId).toBe('root')
  })

  it('says that no answer came once the server would have taken it', () => {
    const { result } = renderHook(() => useThreadQuestions('q1'))
    act(() => expectAnswer(question))
    act(() => vi.advanceTimersByTime(WAITING_MS - 1))
    expect(result.current[0]?.phase).toBe('waiting')
    act(() => vi.advanceTimersByTime(1))
    expect(result.current[0]?.phase).toBe('late')
    act(() => forget('q1'))
    expect(result.current).toEqual([])
  })

  it('waits for nothing when the message does not ask Syna', () => {
    const { result } = renderHook(() => useThreadQuestions('q1'))
    act(() => expectAnswer({ ...question, mentions: [] }))
    expect(result.current).toEqual([])
  })
})
