import { BlockNoteEditor } from '@blocknote/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { databaseKeys } from '@/features/databases/api'
import type { View } from '@/features/databases/model/types'
import { Toaster } from '@/lib/toast'
import { pastedDatabaseBlocks, usePastedBlockViews } from './pastedViews'
import { pageExtensions, pageSchema } from './schema'
import type { PageEditor } from './schema'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})

interface TestBlock {
  id: string
  type: string
  props: Record<string, string>
  children: TestBlock[]
}

const database = (id: string, viewId: string, children: TestBlock[] = []): TestBlock => ({
  id,
  type: 'databaseView',
  props: { databaseId: 'db', viewId },
  children,
})
const paragraph = (id: string, children: TestBlock[] = []): TestBlock => ({
  id,
  type: 'paragraph',
  props: {},
  children,
})
const inserted = (block: TestBlock, source = 'paste') => ({
  type: 'insert',
  block,
  source: { type: source },
})

describe('pastedDatabaseBlocks', () => {
  it('tells a pasted copy from a block moved, nested ones too', () => {
    const original = database('a', 'own')
    const copy = database('b', 'own')
    const moved = database('c', 'kept')
    const nested = database('d', 'own')
    const holder = paragraph('e', [nested])
    const document = [original, copy, moved, holder]
    const changes = [inserted(copy), inserted(moved, 'drop'), inserted(holder), inserted(nested)]
    expect(pastedDatabaseBlocks(changes, document)).toEqual([
      { id: 'b', databaseId: 'db', viewId: 'own', copied: true },
      { id: 'c', databaseId: 'db', viewId: 'kept', copied: false },
      { id: 'd', databaseId: 'db', viewId: 'own', copied: true },
    ])
  })

  it('finds a block pasted in the editor as a copy', () => {
    // Not in jsdom: what the editor's paste needs of it.
    vi.stubGlobal(
      'ClipboardEvent',
      class extends Event {
        clipboardData = null
      },
    )
    const editor = BlockNoteEditor.create({
      schema: pageSchema,
      extensions: pageExtensions,
      initialContent: [
        { type: 'databaseView', props: { databaseId: 'db', viewId: 'own' } },
        { type: 'paragraph', content: 'After' },
      ],
    }) as unknown as PageEditor
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    const found: unknown[] = []
    editor.onChange((changed, { getChanges }) => {
      found.push(
        ...pastedDatabaseBlocks(
          getChanges() as unknown as Parameters<typeof pastedDatabaseBlocks>[0],
          changed.document as unknown as TestBlock[],
        ),
      )
    }, false)
    editor.setTextCursorPosition(editor.document[1]!, 'end')
    // What the editor puts on the clipboard for a copied database block.
    editor.pasteHTML(
      '<div data-node-type="blockContainer"><div data-content-type="databaseView" ' +
        'data-database-id="db" data-view-id="own"></div></div>',
      true,
    )
    const copy = editor.document.at(-1)!
    expect(copy.props).toEqual({ databaseId: 'db', viewId: 'own' })
    expect(found).toEqual([{ id: copy.id, databaseId: 'db', viewId: 'own', copied: true }])
    host.remove()
    vi.unstubAllGlobals()
  })

  it('leaves typed changes, undo and blocks naming no view alone', () => {
    const original = database('a', 'own')
    const typed = database('b', 'own')
    const restored = database('c', 'own')
    const first = database('d', '')
    const document = [original, typed, restored, first]
    const changes = [inserted(typed, 'local'), inserted(restored, 'undo'), inserted(first)]
    expect(pastedDatabaseBlocks(changes, document)).toEqual([])
  })
})

const ownView = (id: string): View => ({
  id,
  name: 'Sprint',
  layout: 'board',
  database_id: 'db',
  position: 0,
  config: {},
  filter_revision: 0,
  has_missing_properties: false,
  page_id: 'page',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
})

describe('usePastedBlockViews', () => {
  it('gives a pasted copy of a block its own copy of the view, and keeps a moved one', async () => {
    const client = new QueryClient()
    client.setQueryData(databaseKeys.blockView('own'), ownView('own'))
    post.mockResolvedValue({ data: ownView('copy'), response: { ok: true } })
    const document = [database('a', 'own'), database('b', 'own')]
    let listener: ((editor: unknown, context: { getChanges: () => unknown }) => void) | undefined
    const updateBlock = vi.fn()
    const editor = {
      document,
      onChange: vi.fn((callback: typeof listener) => {
        listener = callback
        return () => {}
      }),
      getBlock: (id: string) => document.find((block) => block.id === id),
      updateBlock,
    }
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <Toaster>{children}</Toaster>
      </QueryClientProvider>
    )
    renderHook(() => usePastedBlockViews(editor as unknown as PageEditor, 'page', true), {
      wrapper,
    })
    // Only what this person changes, not what others do.
    expect(editor.onChange).toHaveBeenCalledWith(expect.any(Function), false)

    listener!(editor, { getChanges: () => [inserted(document[1]!)] })
    await waitFor(() =>
      expect(updateBlock).toHaveBeenCalledExactlyOnceWith('b', { props: { viewId: 'copy' } }),
    )
    expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/databases/{database_id}/views', {
      params: { path: { database_id: 'db' } },
      body: { name: 'Sprint', layout: 'board', page_id: 'page', source_view_id: 'own' },
    })

    // Cut and pasted back: the same block, its view kept.
    document.splice(0, 1)
    listener!(editor, { getChanges: () => [inserted(document[0]!)] })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(post).toHaveBeenCalledOnce()
    expect(updateBlock).toHaveBeenCalledOnce()
  })
})
