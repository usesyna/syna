import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AskSource } from './api'
import { LEAVE_MS, useLeavingRows } from './leaving'

const source = (number: number) => ({ number, state: 'available' }) as AskSource

describe('useLeavingRows', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('keeps the sources that left for one fold, in their place, then drops them', () => {
    const reading = [source(1), source(2), source(3)]
    const { result, rerender } = renderHook(({ sources }) => useLeavingRows(sources), {
      initialProps: { sources: reading },
    })
    expect(result.current.map((row) => row.leaving)).toEqual([false, false, false])

    rerender({ sources: [source(1), source(3)] })
    expect(result.current.map((row) => [row.source.number, row.leaving])).toEqual([
      [1, false],
      [2, true],
      [3, false],
    ])

    act(() => vi.advanceTimersByTime(LEAVE_MS))
    expect(result.current.map((row) => row.source.number)).toEqual([1, 3])
  })
})
