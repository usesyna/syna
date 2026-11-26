import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { fileKeys } from './api'
import { UploadManager } from './uploads'
import type { UploadTarget } from './uploads'

const target: UploadTarget = {
  workspaceId: 'w',
  workspaceSlug: 'ws',
  projectId: 'p1',
  projectName: 'Atlas',
  levelRank: 10,
}

interface Pending {
  body: FormData
  onProgress: (fraction: number) => void
  signal: AbortSignal
  resolve: (value: unknown) => void
  reject: (error: unknown) => void
}

function setup() {
  const sent: Pending[] = []
  const send = vi.fn(
    (
      _url: string,
      body: FormData,
      options: { onProgress: (f: number) => void; signal: AbortSignal },
    ) =>
      new Promise<unknown>((resolve, reject) => {
        sent.push({ body, ...options, resolve, reject })
        options.signal.addEventListener('abort', () =>
          reject(new DOMException('cancelled', 'AbortError')),
        )
      }),
  )
  const queryClient = new QueryClient()
  const manager = new UploadManager(queryClient, send as never)
  return { manager, sent, send, queryClient }
}

const files = (...names: string[]) => names.map((name) => new File(['x'], name))
const stored = (id: string) => [{ item: { id }, extraction: { state: 'queued' } }]
const phases = (manager: UploadManager) => manager.getSnapshot().map((entry) => entry.phase)
const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

describe('UploadManager', () => {
  it('sends one upload batch id with every file chosen together, and a new one per batch', async () => {
    const { manager, sent } = setup()
    manager.add(target, files('a', 'b'))
    manager.add(target, files('c'))
    const ids = sent.map((request) => request.body.get('upload_batch_id'))
    expect(ids[0]).toMatch(/^[0-9a-f-]{36}$/)
    expect(ids[1]).toBe(ids[0])
    expect(ids[2]).not.toBe(ids[0])

    // A file sent again keeps the batch it was chosen with.
    sent[1]!.reject(new Error('offline'))
    await flush()
    const failed = manager.getSnapshot()[1]!
    manager.retry(failed.id)
    expect(sent.at(-1)!.body.get('upload_batch_id')).toBe(ids[0])
  })

  it('sends one request per file, three at a time, with the level', async () => {
    const { manager, sent, send } = setup()
    manager.add(target, files('a', 'b', 'c', 'd'))
    expect(send).toHaveBeenCalledTimes(3)
    expect(sent[0]!.body.get('level_rank')).toBe('10')
    expect(sent[0]!.body.getAll('files')).toHaveLength(1)
    expect(phases(manager)).toEqual(['sending', 'sending', 'sending', 'waiting'])

    sent[0]!.resolve(stored('i1'))
    await flush()
    expect(send).toHaveBeenCalledTimes(4)
    expect(phases(manager)[0]).toBe('stored')
  })

  it('leaves the level out in a workspace without levels', () => {
    const { manager, sent } = setup()
    manager.add({ ...target, levelRank: null }, files('a'))
    expect(sent[0]!.body.has('level_rank')).toBe(false)
  })

  it('reports real progress, then saving once every byte has gone', () => {
    const { manager, sent } = setup()
    manager.add(target, files('a'))
    sent[0]!.onProgress(0.4)
    expect(manager.getSnapshot()[0]).toMatchObject({ phase: 'sending', progress: 0.4 })
    sent[0]!.onProgress(1)
    expect(manager.getSnapshot()[0]).toMatchObject({ phase: 'saving', progress: 1 })
  })

  it('seeds the file state, so reading the text starts from what the server said', async () => {
    const { manager, sent, queryClient } = setup()
    manager.add(target, files('a'))
    sent[0]!.resolve(stored('item-1'))
    await flush()
    expect(manager.getSnapshot()[0]).toMatchObject({ phase: 'stored', itemId: 'item-1' })
    expect(queryClient.getQueryData(fileKeys.file('item-1'))).toBeDefined()
  })

  it('cancels a file on its way and one still waiting', async () => {
    const { manager, send } = setup()
    manager.add(target, files('a', 'b', 'c', 'd'))
    const [a, , , d] = manager.getSnapshot()
    manager.cancel(d!.id)
    manager.cancel(a!.id)
    await flush()
    expect(phases(manager)).toEqual(['cancelled', 'sending', 'sending', 'cancelled'])
    expect(send).toHaveBeenCalledTimes(3)
  })

  it('does not cancel a file the server already has in full', () => {
    const { manager, sent } = setup()
    manager.add(target, files('a'))
    sent[0]!.onProgress(1)
    manager.cancel(manager.getSnapshot()[0]!.id)
    expect(phases(manager)).toEqual(['saving'])
  })

  it('keeps the error of a failed file and sends it again on retry', async () => {
    const { manager, sent, send } = setup()
    manager.add(target, files('a'))
    sent[0]!.reject(new ApiError(0))
    await flush()
    expect(manager.getSnapshot()[0]).toMatchObject({ phase: 'failed' })
    expect(manager.getSnapshot()[0]!.error).toBeInstanceOf(ApiError)

    manager.retry(manager.getSnapshot()[0]!.id)
    expect(send).toHaveBeenCalledTimes(2)
    expect(manager.getSnapshot()[0]).toMatchObject({ phase: 'sending', progress: 0 })
  })

  it('dismisses finished files only, and clears them together', async () => {
    const { manager, sent } = setup()
    manager.add(target, files('a', 'b'))
    const [a, b] = manager.getSnapshot()
    manager.dismiss(a!.id)
    expect(manager.getSnapshot()).toHaveLength(2)
    sent[0]!.resolve(stored('i1'))
    await flush()
    manager.clearFinished()
    expect(manager.getSnapshot().map((entry) => entry.id)).toEqual([b!.id])
  })

  it('stops everything on reset', () => {
    const { manager } = setup()
    manager.add(target, files('a', 'b'))
    manager.reset()
    expect(manager.getSnapshot()).toEqual([])
  })
})
