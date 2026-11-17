import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { throttle } from './throttle'

describe('throttle', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('runs the first call at once and the last one at the end of the interval', () => {
    const run = vi.fn()
    const throttled = throttle(run, 50)
    throttled()
    expect(run).toHaveBeenCalledTimes(1)
    throttled()
    throttled()
    expect(run).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(50)
    expect(run).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(500)
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('flushes a waiting call, and cancels one', () => {
    const run = vi.fn()
    const throttled = throttle(run, 50)
    throttled()
    throttled()
    throttled.flush()
    expect(run).toHaveBeenCalledTimes(2)
    throttled()
    throttled.cancel()
    vi.advanceTimersByTime(100)
    expect(run).toHaveBeenCalledTimes(2)
  })
})
