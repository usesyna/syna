import { afterEach, describe, expect, it, vi } from 'vitest'
import { addLine, clearLines, dismissLine, settleInvocation } from './ephemeral'
import { renderHook, act } from '@testing-library/react'
import { useLines } from './ephemeral'

const base = {
  conversationId: 'c1',
  threadRootId: null,
  from: 'Poll bot',
  body: 'Only you see this',
}

afterEach(() => {
  clearLines()
  vi.useRealTimers()
})

describe('ephemeral lines', () => {
  it('belong to one conversation and one thread', () => {
    const { result } = renderHook(() => useLines('c1', null))
    act(() => {
      addLine(base)
      addLine({ ...base, conversationId: 'c2' })
      addLine({ ...base, threadRootId: 't1' })
    })
    expect(result.current).toHaveLength(1)
  })

  it('can be dismissed', () => {
    const { result } = renderHook(() => useLines('c1', null))
    let id = ''
    act(() => {
      id = addLine(base)
    })
    act(() => dismissLine(id))
    expect(result.current).toHaveLength(0)
  })

  it('lets the answer replace the line that waited for it', () => {
    const { result } = renderHook(() => useLines('c1', null))
    act(() => {
      addLine({ ...base, body: 'Waiting', invocationId: 'inv' })
    })
    expect(result.current[0]!.body).toBe('Waiting')
    act(() => settleInvocation('inv'))
    expect(result.current).toHaveLength(0)
  })

  it('goes away by itself when it has an end', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useLines('c1', null))
    act(() => {
      addLine({ ...base, until: Date.now() + 5000 })
    })
    expect(result.current).toHaveLength(1)
    act(() => vi.advanceTimersByTime(5001))
    expect(result.current).toHaveLength(0)
  })
})
