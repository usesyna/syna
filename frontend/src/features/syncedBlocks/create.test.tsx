import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageEditor } from '@/features/pages/editor/schema'
import { syncedBlockKeys, useCreateSyncedBlock } from './api'
import { syncableSelection, syncedText } from './SyncSelectionButton'
import type { SelectedBlock } from './SyncSelectionButton'

afterEach(() => vi.unstubAllGlobals())

const text = (
  id: string,
  children: SelectedBlock[] = [],
  content: unknown[] = [],
): SelectedBlock => ({
  id,
  type: 'paragraph',
  content,
  children,
})
const ids = (editor: PageEditor) => syncableSelection(editor).map((block) => block.id)

function editorWith(blocks: unknown[], parents: Record<string, string | undefined> = {}) {
  return {
    getSelection: () => ({ blocks }),
    getParentBlock: (id: string) => (parents[id] ? { id: parents[id] } : undefined),
  } as unknown as PageEditor
}

it('offers to sync only text blocks that sit side by side', () => {
  expect(ids(editorWith([text('a'), text('b', [text('c')])]))).toEqual(['a', 'b'])
  const image = { id: 'i', type: 'image', children: [] }
  expect(ids(editorWith([text('a'), image]))).toEqual([])
  expect(ids(editorWith([text('a', [image])]))).toEqual([])
  expect(ids(editorWith([text('a'), text('b')], { b: 'a' }))).toEqual([])
  expect(ids(editorWith([]))).toEqual([])
})

it('offers to sync no text holding what a synced block would lose', () => {
  const words = { type: 'text', text: 'See ', styles: {} }
  const mention = { type: 'pageMention', props: { pageId: 'p' } }
  const link = { type: 'link', href: 'https://example.com', content: [words] }
  expect(ids(editorWith([text('a', [], [words])]))).toEqual(['a'])
  expect(ids(editorWith([text('a', [], [words, mention])]))).toEqual([])
  expect(ids(editorWith([text('a', [], [link])]))).toEqual([])
  expect(ids(editorWith([text('a', [text('b', [], [mention])])]))).toEqual([])
})

it('reads the text of the blocks as the server takes it', () => {
  const run = (value: string, bold = false) => ({
    type: 'text',
    text: value,
    styles: bold ? { bold: true } : {},
  })
  const title = text('t', [], [run('Status', true)])
  const owner = text('o', [text('n', [], [run('Nested')])], [run('Owner: '), run('Sara', true)])
  expect(syncedText([title, owner])).toEqual({ title: 'Status', lines: ['Owner: Sara', 'Nested'] })
  expect(syncedText([owner])).toEqual({ title: '', lines: ['Owner: Sara', 'Nested'] })
  const heading = { ...text('h', [], [run('Plan')]), type: 'heading' }
  expect(syncedText([heading])).toEqual({ title: 'Plan', lines: [] })
  const lead = text('l', [], [run('Before the release:')])
  const item = { ...text('i', [], [run('Build signed')]), type: 'bulletListItem' }
  expect(syncedText([lead, item])).toEqual({ title: 'Before the release', lines: ['Build signed'] })
  // At most 200 characters without the colon; an emoji is one character.
  const full = text('f', [], [run('x'.repeat(200) + ':')])
  expect(syncedText([full, item]).title).toBe('x'.repeat(200))
  const emoji = text('e', [], [run('🚀'.repeat(150))])
  expect(syncedText([emoji, item]).title).toBe('🚀'.repeat(150))
  const long = text('x', [], [run('x'.repeat(201))])
  expect(syncedText([long, item])).toEqual({ title: '', lines: ['x'.repeat(201), 'Build signed'] })
  expect(syncedText([lead, owner])).toEqual({
    title: '',
    lines: ['Before the release:', 'Owner: Sara', 'Nested'],
  })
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
  const seen = { title: 'Status', lines: ['Owner: Sara'] }
  result.current.mutate({ pageId: 'page', replaceIds: ['a', 'b'], seen })
  await waitFor(() => expect(result.current.isSuccess).toBe(true), { timeout: 3000 })
  // With the text this person saw: the server makes nothing of other text.
  expect(bodies).toEqual([
    { anchor_id: null, replace_ids: ['a', 'b'], ...seen },
    { anchor_id: null, replace_ids: ['a', 'b'], ...seen },
  ])
  expect(result.current.data?.container_id).toBe('container')
  expect(client.getQueryData(syncedBlockKeys.block('block'))).toEqual(made.block)
})
