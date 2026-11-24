import { EditorView } from '@codemirror/view'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageOut } from '@/features/pages/api'
import HtmlPageBody from './HtmlPageBody'

const page: Pick<PageOut, 'id' | 'title' | 'version' | 'trashed_at'> = {
  id: 'demo',
  title: 'HTML demo',
  version: 1,
  trashed_at: null,
}

function renderPage(canEdit: boolean) {
  const router = createMemoryRouter([
    { path: '/', element: <HtmlPageBody page={page} canEdit={canEdit} /> },
  ])
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function checkFrame(frame: HTMLElement, revision: number) {
  expect(frame).toHaveAttribute('src', `/api/v1/html-pages/demo/document?v=${revision}`)
  expect(frame).toHaveAttribute(
    'sandbox',
    'allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms allow-modals allow-downloads',
  )
  expect(frame).not.toHaveAttribute('srcdoc')
  expect(frame).toHaveAttribute('referrerpolicy', 'no-referrer')
  expect(frame).toHaveAttribute('loading', 'lazy')
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('autosaves the CodeMirror source before refreshing its sandboxed preview', async () => {
  const original = { html: '<p>Original</p>', revision: 1 }
  const html = '<p id="new-content">Changed</p><script>console.log(1)</script>'
  const fetch = vi.fn(async (request: Request) => {
    expect(new URL(request.url).pathname).toBe('/api/v1/html-pages/demo/source')
    if (request.method === 'GET') return Response.json(original)
    expect(await request.json()).toEqual({ html, base_revision: 1 })
    return Response.json({ html, revision: 2 })
  })
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage(true)
  const source = await screen.findByRole('textbox', { name: 'HTML source' })
  checkFrame(screen.getByTitle('HTML demo'), 1)

  const view = EditorView.findFromDOM(source)!
  act(() => view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: html } }))
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('status')).toHaveTextContent('Saving')
  await waitFor(() => checkFrame(screen.getByTitle('HTML demo'), 2))
  expect(screen.getByRole('status')).toHaveTextContent('Saved')
  expect(container.querySelector('#new-content')).toBeNull()
  expect(container.querySelector('script')).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'Full-width preview' }))
  expect(source).not.toBeVisible()
  checkFrame(screen.getByTitle('HTML demo'), 2)
})

it('shows a full-width sandboxed document for a viewer without fetching the source', () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  renderPage(false)
  checkFrame(screen.getByTitle('HTML demo'), 1)
  expect(screen.queryByRole('textbox', { name: 'HTML source' })).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})
