import { EditorView } from '@codemirror/view'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Database, Property, Row } from '@/features/databases/model/types'
import { useDatabaseActions } from '@/features/databases/useDatabaseActions'
import HtmlPageBody from '@/features/htmlPages/HtmlPageBody'
import type { PageOut } from '@/features/pages/api'
import { TitleField } from '@/features/pages/page/TitleField'
import { Toaster } from '@/lib/toast'

// What a value that the server did not take leaves on the phone: what is surely of who wrote it
// apart from the rest, which goes after some days.
const keepText = vi.hoisted(() => vi.fn(() => Promise.resolve('kept')))
vi.mock('@/features/app/waiting', async (original) => ({
  ...(await original<typeof import('@/features/app/waiting')>()),
  keepText,
}))
vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  inApp: true,
}))

let source = ''
beforeEach(() => {
  keepText.mockClear()
  vi.stubGlobal('fetch', (request: Request) =>
    request.method === 'GET'
      ? Promise.resolve(Response.json({ html: source, revision: 1 }))
      : Promise.reject(new TypeError('Load failed')),
  )
})
afterEach(() => vi.unstubAllGlobals())

function Around({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter([{ path: '/', element: children }])
  return (
    <QueryClientProvider client={client}>
      <Toaster>
        <RouterProvider router={router} />
      </Toaster>
    </QueryClientProvider>
  )
}
const kept = (of: string, typed: string, whole: string) =>
  waitFor(() => expect(keepText).toHaveBeenLastCalledWith(of, { typed, whole }, false))

it.each([
  ['', 'Brand new', 'Brand new', 'Brand new'],
  ['Of others', ' mine', 'mine', 'Of others mine'],
])('keeps of the title "%s" what was typed', async (title, text, typed, whole) => {
  render(
    <TitleField
      page={{ id: 'p1', title } as PageOut}
      editable
      onEnter={() => {}}
      onPendingChange={() => {}}
    />,
    { wrapper: Around },
  )
  await userEvent.type(screen.getByRole('textbox'), `${text}{Enter}`)
  await kept('p1', typed, whole)
})

it.each([
  ['', '<p>Mine</p>', '<p>Mine</p>', '<p>Mine</p>'],
  ['<p>Others</p>', 'mine', 'mine', '<p>Others</p>mine'],
])('keeps of the source "%s" what was typed', async (html, insert, typed, whole) => {
  source = html
  const page = { id: 'h1', title: 'Page', version: 1, trashed_at: null } as PageOut
  render(<HtmlPageBody page={page} canEdit />, { wrapper: Around })
  const view = EditorView.findFromDOM(await screen.findByRole('textbox', { name: 'HTML source' }))!
  act(() => view.dispatch({ changes: { from: html.length, insert }, userEvent: 'input.type' }))
  await kept('h1', typed, whole)
})

it.each([
  ['', 'Brand new', 'Brand new'],
  ['Of others', 'Of others, changed', ''],
])('keeps of the cell "%s" all of it only where it was empty', async (before, after, typed) => {
  const prop = { id: 'text', name: 'Text', type: 'text', config: {} } as unknown as Property
  const row = { id: 'r1', version: 1, level_rank: 10, values: { text: before } } as unknown as Row
  const database = { id: 'd1', properties: [prop], views: [] } as unknown as Database
  const { result } = renderHook(() => useDatabaseActions(database), { wrapper: Around })
  await act(async () => void (await result.current.editCell(row, prop, after)))
  await kept('r1', typed, after)
})
