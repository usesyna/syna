import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { Connection, RoutingRule } from './api'
import { RulesSection } from './Routing'

afterEach(() => vi.unstubAllGlobals())

const acme = {
  id: 'acme',
  slug: 'acme',
  name: 'Acme',
  kind: 'company',
  role: 'admin',
  clearance_rank: 20,
} as Workspace
const connection = {
  id: 'github',
  scope: 'shared',
  workspace_id: 'acme',
  project_id: 'infra',
  level_rank: 20,
  private: false,
} as Connection
const at = '2026-12-01T10:00:00Z'

const rule = (changes: Partial<RoutingRule>): RoutingRule => ({
  id: 'r1',
  connection_id: 'github',
  position: 0,
  conditions: {
    labels: ['ops'],
    item_types: [],
    authors: [],
    fields: {},
    text_contains: null,
  },
  workspace_id: 'acme',
  project_id: 'infra',
  level_rank: 20,
  private: false,
  state: 'active',
  state_message: null,
  state_message_code: null,
  created_by_id: 'marta',
  accepted_by_id: null,
  accepted_at: null,
  created_at: at,
  updated_at: at,
  hidden: false,
  ...changes,
})

async function setup(listed: RoutingRule) {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [acme] })
  client.setQueryData(queryKeys.projects('acme'), [
    { id: 'infra', name: 'Infrastructure', role: 'admin', default_level_rank: 20 },
  ])
  client.setQueryData(queryKeys.levels('acme'), [{ rank: 20, name: 'Restricted' }])
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) => {
    const path = new URL(request.url).pathname
    if (request.method === 'DELETE') {
      return Response.json({ detail: 'This rule changed since you saw it' }, { status: 409 })
    }
    if (path.endsWith('/routing-rules')) return Response.json([listed])
    if (path.endsWith('/suggestions')) return Response.json([])
    if (path.endsWith('/preview')) {
      return Response.json({ checked: 0, matched: 0, taken_first: 0, examples: [] })
    }
    return Response.json([])
  })
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ShellPageContext.Provider
          value={{
            workspace: acme,
            setTitle: () => {},
            topBarSlots: { actions: null, level: null, presence: null },
          }}
        >
          <TooltipProvider>
            <Toaster>
              <RulesSection connection={connection} />
            </Toaster>
          </TooltipProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const sent = (method: string) =>
    new URL(fetch.mock.calls.map(([call]) => call).find((call) => call.method === method)!.url)
  return { user: userEvent.setup(), fetch, sent }
}

it('removes a rule of the source only as it was listed', async () => {
  const { user, sent } = await setup(rule({}))

  await user.click(await screen.findByRole('button', { name: 'Remove rule' }))

  expect(
    await screen.findByText('This rule changed since it was listed: here it is as it is now.'),
  ).toBeVisible()
  expect(Object.fromEntries(sent('DELETE').searchParams)).toEqual({ expected_updated_at: at })
})

it('refuses a waiting rule of the source, which holds only while it still waits', async () => {
  const { user, fetch, sent } = await setup(rule({ state: 'pending' }))

  await user.click(await screen.findByRole('button', { name: 'Remove rule' }))

  await waitFor(() =>
    expect(fetch.mock.calls.some(([call]) => call.method === 'DELETE')).toBe(true),
  )
  const url = sent('DELETE')
  expect(url.pathname).toBe('/api/v1/connections/github/routing-rules/r1')
  expect(Object.fromEntries(url.searchParams)).toEqual({ expected_updated_at: at, pending: 'true' })
})
