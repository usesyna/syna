import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LayoutRequest } from './useLayout'

class FakeWorker {
  static all: FakeWorker[] = []
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: (() => void) | null = null
  posted: { id: number; request: LayoutRequest }[] = []
  terminated = false

  constructor() {
    FakeWorker.all.push(this)
  }

  postMessage(message: { id: number; request: LayoutRequest }) {
    this.posted.push(message)
  }

  terminate() {
    this.terminated = true
  }

  /** Sends the answer to the request that was posted at `index`. */
  answer(index = 0) {
    const id = this.posted[index]?.id
    this.onmessage?.({ data: { id, points: [['a', { x: 1, y: 2 }]] } } as MessageEvent)
  }
}

function workerAt(index: number): FakeWorker {
  const found = FakeWorker.all[index]
  if (!found) throw new Error(`no worker ${index}`)
  return found
}

// Large enough to leave the main thread.
const requestOf = (tag: string): LayoutRequest => ({
  kind: 'overview',
  nodes: Array.from({ length: 450 }, (_, index) => ({ id: `${tag}${index}`, radius: 4 })),
  edges: [],
})

async function load() {
  vi.resetModules()
  return (await import('./useLayout')).useLayout
}

describe('useLayout', () => {
  beforeEach(() => {
    FakeWorker.all = []
    vi.stubGlobal('Worker', FakeWorker)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('answers a large request from the worker', async () => {
    const useLayout = await load()
    const request = requestOf('a')
    const { result } = renderHook(() => useLayout(request, 'scene'))
    expect(result.current).toMatchObject({ points: null, pending: true, failed: false })

    const worker = workerAt(0)
    act(() => worker.answer())

    expect(result.current.pending).toBe(false)
    expect(result.current.points?.get('a')).toEqual({ x: 1, y: 2 })
  })

  it('stops the worker of a request that is replaced, so that it does not work it out', async () => {
    const useLayout = await load()
    const first = requestOf('a')
    const second = requestOf('b')
    const { result, rerender } = renderHook(({ request }) => useLayout(request, 'scene'), {
      initialProps: { request: first },
    })
    const stale = workerAt(0)

    rerender({ request: second })

    expect(stale.terminated).toBe(true)
    expect(FakeWorker.all).toHaveLength(2)
    const fresh = workerAt(1)
    expect(fresh.posted).toHaveLength(1)
    expect(fresh.posted[0]?.request).toBe(second)
    // An answer that the old worker still sends is not taken for the new request.
    act(() => stale.answer())
    expect(result.current.pending).toBe(true)
    act(() => fresh.answer())
    expect(result.current.pending).toBe(false)
  })

  it('keeps the worker of a request that was answered', async () => {
    const useLayout = await load()
    const { rerender } = renderHook(({ request }) => useLayout(request, 'scene'), {
      initialProps: { request: requestOf('a') },
    })
    const worker = workerAt(0)
    act(() => worker.answer())

    rerender({ request: requestOf('b') })

    expect(worker.terminated).toBe(false)
    expect(FakeWorker.all).toHaveLength(1)
  })

  it('stops waiting when the worker fails, and tries again with the next request', async () => {
    const useLayout = await load()
    const { result, rerender } = renderHook(({ request }) => useLayout(request, 'scene'), {
      initialProps: { request: requestOf('a') },
    })
    const broken = workerAt(0)

    act(() => broken.onerror?.())

    expect(result.current).toMatchObject({ pending: false, failed: true })
    expect(broken.terminated).toBe(true)

    rerender({ request: requestOf('b') })

    expect(result.current).toMatchObject({ pending: true, failed: false })
    expect(FakeWorker.all).toHaveLength(2)
  })
})
