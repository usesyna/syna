import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { clearOffer } from '@/features/databases/undoOffer'
import i18n from '@/i18n'
import { useActiveHistoryWorkspace } from '@/lib/historyOwner'
import { Toaster } from '@/lib/toast'
import { sidebarKeys, useSidebarLayout } from './api'
import type { SavedLayout } from './api'
import { favouriteKeys, useFavouriteActions } from './favouritesApi'
import { EMPTY_LAYOUT } from './layout'
import { useSidebarUndo, useSidebarUndoShortcut } from './undo'

const fetchMock = vi.hoisted(() => {
  const mock = vi.fn<(input: Request) => Promise<Response>>()
  globalThis.fetch = mock as unknown as typeof fetch
  return mock
})

beforeAll(() => i18n.changeLanguage('en'))
afterEach(() => {
  clearOffer()
  vi.useRealTimers()
  fetchMock.mockReset()
})

function setup({ rejectSave = false } = {}) {
  vi.useFakeTimers()
  const client = new QueryClient()
  const layouts = new Map<string, SavedLayout>()
  client.setQueryData(['me'], { user: { id: 'account' } })
  const defaults = { layout: EMPTY_LAYOUT, updated_at: null }
  for (const workspace of ['a', 'b']) {
    client.setQueryData(sidebarKeys.layout(workspace, 'account'), defaults)
    layouts.set(workspace, defaults)
  }
  const favourites = new Map(
    ['a', 'b'].map((scope) => [
      scope,
      ['first', 'second'].map((id) => ({ kind: 'page', target_id: id, favourite_id: id })),
    ]),
  )
  for (const [scope, items] of favourites) client.setQueryData(favouriteKeys.list(scope), items)
  const onFailed = vi.fn()
  let version = 0
  fetchMock.mockImplementation(async (request) => {
    const url = new URL(request.url)
    const workspace = url.pathname.split('/')[4]!
    if (url.pathname.includes('/favourites')) {
      const items = favourites.get(workspace)!
      if (request.method === 'PUT') {
        if (rejectSave) return new Response(null, { status: 500 })
        const { items: wanted, expected_items } = await request.json()
        expect(expected_items.map((item: { target_id: string }) => item.target_id)).toEqual(
          items.map((item) => item.target_id),
        )
        favourites.set(
          workspace,
          items.map((_, i) => items.find((item) => item.target_id === wanted[i].target_id)!),
        )
      }
      return Response.json({ items: favourites.get(workspace) })
    }
    const current = layouts.get(workspace)!
    if (request.method === 'DELETE') {
      expect(url.searchParams.get('expected_updated_at')).toBe(current.updated_at)
      layouts.set(workspace, defaults)
      return new Response(null, { status: 204 })
    }
    if (request.method === 'PUT') {
      if (rejectSave) return new Response(null, { status: 500 })
      const { expected_updated_at, layout } = await request.json()
      expect(expected_updated_at).toBe(current.updated_at)
      const saved = { layout, updated_at: new Date(++version * 1000).toISOString() }
      layouts.set(workspace, saved)
      return Response.json(saved)
    }
    return Response.json(current)
  })

  function Sidebar({ workspace }: { workspace: string }) {
    useActiveHistoryWorkspace(workspace)
    useSidebarUndoShortcut(workspace)
    const offerUndo = useSidebarUndo(workspace)
    const { saved, change } = useSidebarLayout(workspace)
    const { reorder } = useFavouriteActions(workspace)
    return (
      <div data-undo-scope="sidebar">
        {['one', 'two'].map((item) => (
          <button
            key={item}
            onClick={() =>
              offerUndo(
                { title: `Hidden ${item}` },
                change(
                  { ...EMPTY_LAYOUT, hidden_tools: [...(saved?.layout.hidden_tools ?? []), item] },
                  onFailed,
                ),
              )
            }
          >
            Hide {item}
          </button>
        ))}
        <button onClick={() => reorder(['page:second', 'page:first'])}>Reorder favourites</button>
        <button>Sidebar</button>
      </div>
    )
  }

  const tree = (workspace: string) => (
    <QueryClientProvider client={client}>
      <Toaster>
        <Sidebar workspace={workspace} />
      </Toaster>
    </QueryClientProvider>
  )
  const rendered = render(tree('a'))
  return {
    ...rendered,
    switchTo: (workspace: string) => rendered.rerender(tree(workspace)),
    hide: async (item: string, save = true) => {
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: `Hide ${item}` }))
      })
      if (save) await act(() => vi.advanceTimersByTimeAsync(600))
    },
    shortcut: async (redo = false) => {
      await act(async () => {
        fireEvent.keyDown(screen.getByRole('button', { name: 'Sidebar' }), {
          key: 'z',
          ctrlKey: true,
          shiftKey: redo,
        })
      })
    },
    hidden: (workspace: string) => layouts.get(workspace)?.layout.hidden_tools,
    favouriteOrder: (workspace: string) => favourites.get(workspace)?.map((item) => item.target_id),
    cachedLayout: (workspace: string) =>
      client.getQueryData<SavedLayout>(sidebarKeys.layout(workspace, 'account'))?.layout
        .hidden_tools,
    cachedOrder: (workspace: string) =>
      client
        .getQueryData<{ target_id: string }[]>(favouriteKeys.list(workspace))
        ?.map((item) => item.target_id),
    onFailed,
  }
}

it('does not replay a sidebar offer in a different workspace', async () => {
  const { hide, switchTo, shortcut, hidden } = setup()
  await hide('one')
  switchTo('b')
  await shortcut()
  expect(hidden('a')).toEqual(['one'])
  expect(hidden('b')).toEqual([])
  switchTo('a')
  await shortcut()
  expect(hidden('a')).toEqual([])
})

it('walks back two saved layouts and redoes them using each new confirmed timestamp', async () => {
  const { hide, shortcut, hidden } = setup()
  await hide('one')
  await hide('two')
  expect(hidden('a')).toEqual(['one', 'two'])
  await shortcut()
  expect(hidden('a')).toEqual(['one'])
  await shortcut()
  expect(hidden('a')).toEqual([])
  await shortcut(true)
  expect(hidden('a')).toEqual(['one'])
  await shortcut(true)
  expect(hidden('a')).toEqual(['one', 'two'])
})

it.each([false, true])(
  'settles both pending saves on workspace switch (failure: %s)',
  async (rejectSave) => {
    const app = setup({ rejectSave })
    await app.hide('one', false)
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Reorder favourites' })),
    )
    expect(app.cachedLayout('a')).toEqual(['one'])
    expect(app.cachedOrder('a')).toEqual(['second', 'first'])
    expect(app.hidden('a')).toEqual([])
    expect(app.favouriteOrder('a')).toEqual(['first', 'second'])

    await act(async () => app.switchTo('b'))
    expect(app.hidden('b')).toEqual([])
    expect(app.favouriteOrder('b')).toEqual(['first', 'second'])
    expect(app.hidden('a')).toEqual(rejectSave ? [] : ['one'])
    expect(app.favouriteOrder('a')).toEqual(rejectSave ? ['first', 'second'] : ['second', 'first'])
    expect(app.cachedLayout('a')).toEqual(app.hidden('a'))
    expect(app.cachedOrder('a')).toEqual(app.favouriteOrder('a'))
    expect(app.onFailed).toHaveBeenCalledTimes(rejectSave ? 1 : 0)
  },
)
