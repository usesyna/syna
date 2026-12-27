import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Toaster } from '@/lib/toast'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Report } from './api'
import { ReportCard } from './ReportCard'
import { ReportDialog } from './ReportDialog'

const report: Report = {
  id: 'r',
  workspace_id: 'w',
  kind: 'message',
  target_id: 'm',
  reason: 'harassment',
  note: 'Please look',
  created_at: '2026-12-01T10:00:00Z',
  reporter: { user_id: 'u', name: 'Rosa' },
  reported: { user_id: 'v', name: 'Ugo' },
  place: 'news',
  path: '/w/acme/c/c?message=m',
  copied: null,
  is_gone: false,
  can_remove: true,
}
let sent: { method: string; path: string; body: unknown }[]
let options: { reaches_someone: boolean; needs_copy: boolean; already_reported: boolean }
let shown: Report

beforeEach(() => {
  sent = []
  options = { reaches_someone: true, needs_copy: false, already_reported: false }
  shown = report
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname } = new URL(request.url)
    if (request.method !== 'GET') {
      const text = await request.text()
      sent.push({ method: request.method, path: pathname, body: text ? JSON.parse(text) : null })
      return new Response(null, { status: 204 })
    }
    return Response.json(pathname.endsWith('/options') ? options : shown)
  })
})
afterEach(() => vi.unstubAllGlobals())

function show(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <Toaster>{children}</Toaster>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('sends a reason and a note, and confirms it', async () => {
  const onClose = vi.fn()
  show(<ReportDialog target={{ kind: 'message', id: 'm' }} onClose={onClose} />)
  const send = await screen.findByRole('button', { name: 'Send the report' })
  expect(send).toBeDisabled()
  await userEvent.click(screen.getByRole('radio', { name: 'Harassment or hate' }))
  await userEvent.type(screen.getByRole('textbox'), ' Please look ')
  await userEvent.click(send)
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(sent).toEqual([
    {
      method: 'POST',
      path: '/api/v1/reports',
      body: {
        kind: 'message',
        target_id: 'm',
        workspace_id: null,
        reason: 'harassment',
        note: 'Please look',
        send_copy: false,
      },
    },
  ])
  expect(screen.getByText('Report sent')).toBeVisible()
})

it('says that a copy of a private message is sent before sending it', async () => {
  options = { ...options, needs_copy: true }
  show(<ReportDialog target={{ kind: 'message', id: 'm' }} onClose={() => {}} />)
  expect(await screen.findByText(/sends them a copy of this one message/)).toBeVisible()
  await userEvent.click(screen.getByRole('radio', { name: 'Spam' }))
  await userEvent.click(screen.getByRole('button', { name: 'Send with a copy' }))
  await waitFor(() => expect(sent[0]?.body).toMatchObject({ send_copy: true }))
})

it('says so when nobody would receive it', async () => {
  options = { ...options, reaches_someone: false }
  show(
    <ReportDialog
      target={{ kind: 'person', id: 'v', workspaceId: 'w' }}
      name="Ugo"
      onClose={() => {}}
    />,
  )
  expect(await screen.findByText(/would reach nobody/)).toBeVisible()
  expect(screen.queryByRole('button', { name: /Send/ })).toBeNull()
})

it('deletes the message and closes the report', async () => {
  show(<ReportCard id="r" />)
  expect(await screen.findByText('Please look')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Delete the message' }))
  await userEvent.click(
    (await screen.findAllByRole('button', { name: 'Delete the message' })).at(-1)!,
  )
  await waitFor(() =>
    expect(sent.map(({ method, path }) => `${method} ${path}`)).toEqual([
      'DELETE /api/v1/messages/m',
      'POST /api/v1/reports/r/close',
    ]),
  )
  expect(await screen.findByRole('status')).toHaveTextContent('Removed')
})

it('shows the copy of what a manager does not read, and no way into it', async () => {
  shown = {
    ...report,
    place: null,
    path: null,
    can_remove: false,
    copied: { text: 'A threat', written_at: '2026-12-01T09:00:00Z', files: 1 },
  }
  show(<ReportCard id="r" />)
  expect(await screen.findByText('A threat')).toBeVisible()
  expect(screen.queryByRole('link')).toBeNull()
  expect(screen.queryByRole('button', { name: /Delete/ })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Close as dealt with' }))
  await waitFor(() => expect(sent[0]?.path).toBe('/api/v1/reports/r/close'))
})
