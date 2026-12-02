import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import i18n from '@/i18n'
import { AgentWrite } from './AgentWrite'
import type { AuditEvent } from './describe'

const write: AuditEvent = {
  id: 'event-1',
  occurred_at: '2026-11-17T10:00:00Z',
  workspace_id: 'w1',
  action: 'mcp.write',
  outcome: 'success',
  actor: { user_id: 'u1', name: 'Ada', email: null, token_id: 'token-1', token_name: null },
  target_type: 'page',
  target_id: 'page-1',
  metadata: { tool: 'create_page', client_name: 'Cursor' },
  ip: null,
}

afterEach(() => vi.unstubAllGlobals())

async function renderWrite(response: Response) {
  await i18n.changeLanguage('en')
  const fetchTarget = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fetchTarget)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  queryClient.setQueryData(queryKeys.me, {
    user: { name: 'Ada' },
    workspaces: [{ id: 'w1', slug: 'acme', name: 'Acme', kind: 'company' }],
  })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <AgentWrite event={write} personal />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fetchTarget
}

it('links a write to the target title returned by the read endpoint', async () => {
  await renderWrite(
    new Response(JSON.stringify({ title: 'Field notes', trashed_at: null }), {
      headers: { 'Content-Type': 'application/json' },
    }),
  )
  expect(await screen.findByRole('link', { name: 'Open Field notes' })).toHaveAttribute(
    'href',
    '/w/acme/p/-/pages/page-1',
  )
  expect(screen.getByText('Created a page “Field notes” · Cursor')).toBeVisible()
})

it('leaves the link and title out when the target read is refused', async () => {
  const fetched = await renderWrite(new Response(null, { status: 404 }))
  await waitFor(() => expect(fetched).toHaveBeenCalled())
  expect(screen.getByText('Created a page · Cursor')).toBeVisible()
  expect(screen.queryByRole('link')).toBeNull()
})
