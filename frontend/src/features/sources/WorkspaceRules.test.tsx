import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { RoutingRule } from './api'
import { WorkspaceRulesSection } from './Routing'

afterEach(() => vi.unstubAllGlobals())

const acme = { id: 'acme', slug: 'acme', name: 'Acme', kind: 'company', role: 'admin' } as Workspace
const at = '2026-12-01T10:00:00Z'

const rule = (changes: Partial<RoutingRule>): RoutingRule => ({
  id: 'r1',
  connection_id: 'github',
  position: 0,
  conditions: {
    labels: [],
    item_types: [],
    authors: [],
    fields: { repository: ['secret-plans'] },
    text_contains: null,
  },
  workspace_id: 'acme',
  project_id: 'infra',
  level_rank: 20,
  private: false,
  state: 'pending',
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

async function setup(rules: RoutingRule[]) {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [acme] })
  client.setQueryData(queryKeys.projects('acme'), [
    { id: 'infra', name: 'Infrastructure', role: 'admin', default_level_rank: 20 },
  ])
  client.setQueryData(queryKeys.levels('acme'), [{ rank: 20, name: 'Restricted' }])
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async () =>
    Response.json(rule({ state: 'active' })),
  )
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={client}>
      <Toaster>
        <TooltipProvider>
          <MemoryRouter>
            <WorkspaceRulesSection rules={rules} />
          </MemoryRouter>
        </TooltipProvider>
      </Toaster>
    </QueryClientProvider>,
  )
  const sent = (method: string) =>
    new URL(fetch.mock.calls.map(([call]) => call).find((call) => call.method === method)!.url)
  return { user: userEvent.setup(), fetch, sent }
}

it('lists a rule beyond the reader’s access without what it tests, to refuse only', async () => {
  const { user, fetch, sent } = await setup([
    rule({ hidden: true, conditions: { ...rule({}).conditions, fields: {} } }),
  ])

  expect(screen.getByText(/beyond your access, so it is not shown here/)).toBeVisible()
  expect(screen.queryByText(/secret-plans/)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Refuse' }))

  await waitFor(() => expect(fetch).toHaveBeenCalled())
  const url = sent('DELETE')
  expect(url.pathname).toBe('/api/v1/connections/github/routing-rules/r1')
  expect(Object.fromEntries(url.searchParams)).toEqual({ expected_updated_at: at, pending: 'true' })
})

it('accepts a waiting rule only as it was listed', async () => {
  const { user, fetch, sent } = await setup([rule({})])

  await user.click(screen.getByRole('button', { name: 'Accept' }))

  await waitFor(() => expect(fetch).toHaveBeenCalled())
  const url = sent('POST')
  expect(url.pathname).toBe('/api/v1/connections/github/routing-rules/r1/accept')
  expect(url.searchParams.get('expected_updated_at')).toBe(at)
})

it('removes an active rule only as it was listed, and says so when it changed since', async () => {
  const { user, fetch, sent } = await setup([rule({ state: 'active' })])
  fetch.mockImplementation(async () =>
    Response.json({ detail: 'This rule changed since you saw it' }, { status: 409 }),
  )

  await user.click(screen.getByRole('button', { name: 'Remove rule' }))

  expect(
    await screen.findByText('This rule changed since it was listed: here it is as it is now.'),
  ).toBeVisible()
  expect(Object.fromEntries(sent('DELETE').searchParams)).toEqual({ expected_updated_at: at })
})
