import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageEditor } from '@/features/pages/editor/schema'
import { syncedBlockKeys, useCreateSyncedBlock } from './api'
import { syncableSelection } from './SyncSelectionButton'

afterEach(() => vi.unstubAllGlobals())

const text = (id: string, children: unknown[] = [], content: unknown[] = []) => ({
  id,
  type: 'paragraph',
  content,
  children,
})

function editorWith(blocks: unknown[], parents: Record<string, string | undefined> = {}) {
  return {
    getSelection: () => ({ blocks }),
    getParentBlock: (id: string) => (parents[id] ? { id: parents[id] } : undefined),
  } as unknown as PageEditor
}

it('offers to sync only text blocks that sit side by side', () => {
  expect(syncableSelection(editorWith([text('a'), text('b', [text('c')])]))).toEqual(['a', 'b'])
  const image = { id: 'i', type: 'image', children: [] }
  expect(syncableSelection(editorWith([text('a'), image]))).toEqual([])
  expect(syncableSelection(editorWith([text('a', [image])]))).toEqual([])
  expect(syncableSelection(editorWith([text('a'), text('b')], { b: 'a' }))).toEqual([])
  expect(syncableSelection(editorWith([]))).toEqual([])
})

it('offers to sync no text holding what a synced block would lose', () => {
  const words = { type: 'text', text: 'See ', styles: {} }
  const mention = { type: 'pageMention', props: { pageId: 'p' } }
  const link = { type: 'link', href: 'https://example.com', content: [words] }
  expect(syncableSelection(editorWith([text('a', [], [words])]))).toEqual(['a'])
  expect(syncableSelection(editorWith([text('a', [], [words, mention])]))).toEqual([])
  expect(syncableSelection(editorWith([text('a', [], [link])]))).toEqual([])
  expect(syncableSelection(editorWith([text('a', [text('b', [], [mention])])]))).toEqual([])
})

it('makes and places the block in one request, asking again once for a block not yet there', async () => {
  const bodies: unknown[] = []
  const made = {
    block: { id: 'block', title: '', lines: [], version: 1 },
    container_id: 'container',
  }
  vi.stubGlobal('fetch', async (request: Request) => {
    bodies.push(await request.json())
    return bodies.length === 1
      ? Response.json(
          { detail: 'x', code: 'synced_block.blocks_missing', params: {} },
          { status: 409 },
        )
      : Response.json(made, { status: 201 })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useCreateSyncedBlock(), { wrapper })
  result.current.mutate({ pageId: 'page', replaceIds: ['a', 'b'] })
  await waitFor(() => expect(result.current.isSuccess).toBe(true), { timeout: 3000 })
  expect(bodies).toEqual([
    { anchor_id: null, replace_ids: ['a', 'b'] },
    { anchor_id: null, replace_ids: ['a', 'b'] },
  ])
  expect(result.current.data?.container_id).toBe('container')
  expect(client.getQueryData(syncedBlockKeys.block('block'))).toEqual(made.block)
})
