import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { PageOut } from '@/features/pages/api'
import { pageKeys } from '@/features/pages/api'
import { HTML_HEIGHT } from '@/features/htmlPages/HtmlFrame'
import { HtmlPageEmbed, htmlPageBlockSpec } from './HtmlPageBlock'

afterEach(cleanup)

const page = {
  id: 'demo',
  project_id: 'project',
  workspace_id: 'workspace',
  kind: 'html',
  title: 'Demo',
  version: 4,
  trashed_at: null,
} as PageOut

function show(...items: PageOut[]) {
  const onResize = vi.fn()
  const client = new QueryClient()
  for (const item of items) client.setQueryData(pageKeys.page(item.id), item)
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        {items.map((item) => (
          <HtmlPageEmbed key={item.id} id={item.id} height={0} editable onResize={onResize} />
        ))}
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return onResize
}

function report(source: Window, height: unknown, origin = 'null', type = 'syna-html-height') {
  act(() =>
    window.dispatchEvent(new MessageEvent('message', { source, origin, data: { type, height } })),
  )
}

it('renders a registered HTML block with resizing saved in its props', () => {
  expect(htmlPageBlockSpec().config.type).toBe('htmlPage')
  const onResize = show(page)
  const frame = screen.getByTitle('Demo')
  expect(frame).toHaveAttribute('src', '/api/v1/html-pages/demo/document?v=4')
  expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
  expect(frame.getAttribute('sandbox')).not.toMatch(/allow-modals|allow-top-navigation/)
  expect(frame).not.toHaveAttribute('srcdoc')
  fireEvent.keyDown(screen.getByRole('separator'), { key: 'ArrowDown' })
  expect(onResize).toHaveBeenCalledWith(HTML_HEIGHT.initial + 40)
  fireEvent.keyDown(screen.getByRole('separator'), { key: 'Home' })
  expect(onResize).toHaveBeenLastCalledWith(0)
})

it('only resizes the reporting iframe and clamps its finite height', () => {
  show(page, { ...page, id: 'other', title: 'Other' })
  const frame = screen.getByTitle<HTMLIFrameElement>('Demo')
  const other = screen.getByTitle<HTMLIFrameElement>('Other')
  report(window, 401)
  report(frame.contentWindow!, 401, 'https://not-the-opaque-origin.example')
  report(frame.contentWindow!, 401, 'null', 'unknown')
  report(frame.contentWindow!, '401')
  report(frame.contentWindow!, Infinity)
  expect(frame.style.height).toBe(`${HTML_HEIGHT.initial}px`)

  report(other.contentWindow!, 415)
  expect(frame.style.height).toBe(`${HTML_HEIGHT.initial}px`)
  expect(other.style.height).toBe('415px')
  report(frame.contentWindow!, 50_000)
  expect(frame.style.height).toBe(`${HTML_HEIGHT.max}px`)
  report(frame.contentWindow!, -1)
  expect(frame.style.height).toBe(`${HTML_HEIGHT.min}px`)
  expect(other.style.height).toBe('415px')
})

it('leaves trashed targets out of the embed', () => {
  show({ ...page, trashed_at: '2026-11-24T10:00:00Z' })
  expect(screen.queryByTitle('Demo')).toBeNull()
  expect(screen.queryByText('Demo')).toBeNull()
})
