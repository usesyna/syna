import { EditorView } from '@codemirror/view'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageOut } from '@/features/pages/api'
import { useTitleFocus } from '@/features/pages/page/holdTyping'
import { TitleField } from '@/features/pages/page/TitleField'
import { deferred } from '@/test-utils'
import HtmlPageBody from './HtmlPageBody'

const page: Pick<PageOut, 'id' | 'title' | 'version' | 'trashed_at'> = {
  id: 'demo',
  title: 'HTML demo',
  version: 1,
  trashed_at: null,
}

function renderPage(element: React.ReactElement) {
  const router = createMemoryRouter([{ path: '/', element }])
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
    'allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms allow-downloads',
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
  const { container } = renderPage(<HtmlPageBody page={page} canEdit />)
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
  renderPage(<HtmlPageBody page={page} canEdit={false} />)
  checkFrame(screen.getByTitle('HTML demo'), 1)
  expect(screen.queryByRole('textbox', { name: 'HTML source' })).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

it('gives the title its keys back while the source failed to load, until a retry loads it', async () => {
  const loading = deferred()
  const retrying = deferred()
  let fail = true
  vi.stubGlobal('fetch', async () => {
    if (fail) {
      await loading.promise
      return Response.json({ detail: 'Unavailable' }, { status: 503 })
    }
    await retrying.promise
    return Response.json({ html: '<p>Original</p>', revision: 1 })
  })

  function Page() {
    const { requestFocus, onEditorReady } = useTitleFocus()
    return (
      <>
        <TitleField
          page={page as PageOut}
          editable
          onEnter={requestFocus}
          onPendingChange={vi.fn()}
        />
        <HtmlPageBody page={page} canEdit onReady={onEditorReady} />
      </>
    )
  }

  const user = userEvent.setup()
  renderPage(<Page />)
  const title = screen.getByRole('textbox')
  await user.click(title)
  await user.keyboard('{Enter}x')
  loading.resolve()
  await screen.findByRole('alert')
  expect(title).toHaveFocus()
  expect([...document.querySelectorAll('textarea')]).toEqual([title])

  await user.keyboard('{Enter}')
  expect(title).toHaveFocus()
  expect([...document.querySelectorAll('textarea')]).toEqual([title])

  // While the retry is under way, the keys are held for the editor again.
  fail = false
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  await user.click(title)
  await user.keyboard('{Enter}y')
  expect(title).toHaveValue(page.title)
  retrying.resolve()
  const source = await screen.findByRole('textbox', { name: 'HTML source' })
  await waitFor(() => expect(source).toHaveFocus())
  expect(EditorView.findFromDOM(source)!.state.doc.toString()).toBe('y<p>Original</p>')
})

it('gives the title its keys back when the source fails to load during a composition', async () => {
  const loading = deferred()
  vi.stubGlobal('fetch', async () => {
    await loading.promise
    return Response.json({ detail: 'Unavailable' }, { status: 503 })
  })

  function Page() {
    const { requestFocus, onEditorReady } = useTitleFocus()
    return (
      <>
        <TitleField
          page={page as PageOut}
          editable
          onEnter={requestFocus}
          onPendingChange={vi.fn()}
        />
        <HtmlPageBody page={page} canEdit onReady={onEditorReady} />
      </>
    )
  }

  const user = userEvent.setup()
  renderPage(<Page />)
  const title = screen.getByRole('textbox')
  await user.click(title)
  await user.keyboard('{Enter}')
  const input = document.activeElement as HTMLTextAreaElement
  expect(input).not.toBe(title)
  fireEvent.compositionStart(input)
  fireEvent.input(input, { target: { value: 'ka' } })
  loading.resolve()
  await screen.findByRole('alert')
  expect(title).toHaveFocus()
  expect([...document.querySelectorAll('textarea')]).toEqual([title])
})

it('replays typing after Enter in the title when the source loads and saves it', async () => {
  const loading = deferred()
  const original = '<p>Original</p>'
  const typed = '<p>hi</p>\n'
  const saved = vi.fn()
  vi.stubGlobal('fetch', async (request: Request) => {
    if (request.method === 'GET') {
      await loading.promise
      return Response.json({ html: original, revision: 1 })
    }
    const body = await request.json()
    saved(body)
    return Response.json({ html: body.html, revision: 2 })
  })

  function Page() {
    const { requestFocus, onEditorReady } = useTitleFocus()
    return (
      <>
        <TitleField
          page={page as PageOut}
          editable
          onEnter={requestFocus}
          onPendingChange={vi.fn()}
        />
        <HtmlPageBody page={page} canEdit onReady={onEditorReady} />
      </>
    )
  }

  const user = userEvent.setup()
  // Development replays the source editor's effects, destroying the first CodeMirror view.
  renderPage(
    <StrictMode>
      <Page />
    </StrictMode>,
  )
  const title = screen.getByRole('textbox')
  await user.click(title)
  await user.keyboard('{Enter}<p>hi</p>{Enter}')
  expect(title).toHaveValue(page.title)
  loading.resolve()

  const source = await screen.findByRole('textbox', { name: 'HTML source' })
  expect(source).toHaveFocus()
  const view = EditorView.findFromDOM(source)!
  expect(view.state.doc.toString()).toBe(typed + original)
  expect(view.state.selection.main.head).toBe(typed.length)
  await waitFor(() =>
    expect(saved).toHaveBeenCalledExactlyOnceWith({ html: typed + original, base_revision: 1 }),
  )
  expect(title).toHaveValue(page.title)

  await user.click(screen.getByRole('button', { name: 'Full-width preview' }))
  await user.click(title)
  await user.keyboard('{Enter}')
  expect(title).toHaveFocus()
})
