import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { InboxRouting } from '@/features/sources/api'
import { RoutingDetail, routeEntries, routingTotals } from './Routing'

afterEach(() => vi.unstubAllGlobals())

const acme = { id: 'acme', slug: 'acme', name: 'Acme', kind: 'company', role: 'owner' } as Workspace
const at = '2026-12-01T10:00:00Z'

const ROUTING: InboxRouting = {
  items: [
    {
      id: 'w1',
      connection_id: 'github',
      connection_name: 'GitHub acme-dev',
      connector: 'github',
      workspace_id: 'acme',
      rule_id: null,
      external_id: '3',
      type: 'pull_request',
      title: 'Update the VPC module',
      url: null,
      restricted: false,
      awaiting_parent: false,
      min_level_rank: 0,
      fields: { repository: 'infra-terraform' },
      suggestion: {
        workspace_id: 'acme',
        project_id: 'infra',
        level_rank: 20,
        field: 'repository',
        value: 'infra-terraform',
        count: 5,
      },
      manageable: true,
      created_at: at,
      last_seen_at: at,
    },
  ],
  rules: [
    {
      rule: {
        id: 'r1',
        connection_id: 'github',
        position: 0,
        conditions: {
          labels: [],
          item_types: [],
          authors: [],
          fields: { repository: ['site-*'] },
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
      },
      connection_name: 'GitHub acme-dev',
      connector: 'github',
      author_name: 'Marta Rossi',
      waiting: 3,
      hidden: false,
    },
  ],
  next_cursor: null,
}

async function setup(index: number, routing: InboxRouting = ROUTING) {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'ada', name: 'Ada' }, workspaces: [acme] })
  client.setQueryData(queryKeys.projects('acme'), [
    { id: 'general', name: 'General', role: 'admin', default_level_rank: 10 },
    { id: 'infra', name: 'Infrastructure', role: 'admin', default_level_rank: 20 },
  ])
  client.setQueryData(queryKeys.levels('acme'), [
    { rank: 10, name: 'Internal' },
    { rank: 20, name: 'Restricted' },
  ])
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async (request) =>
    Response.json(
      request.url.includes('/file') ? { item_id: 'item', project_id: 'infra', level_rank: 20 } : {},
    ),
  )
  vi.stubGlobal('fetch', fetch)
  const done = vi.fn()
  const entry = routeEntries(routing, [acme])[index]!
  render(
    <QueryClientProvider client={client}>
      <Toaster>
        <MemoryRouter>
          <RoutingDetail entry={entry} onDone={done} />
        </MemoryRouter>
      </Toaster>
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), fetch, done }
}

it('lists rules to accept before items to sort, within the workspace asked for', () => {
  expect(routeEntries(ROUTING, [acme]).map((entry) => entry.kind)).toEqual(['rule', 'item'])
  expect(routeEntries(ROUTING, [acme], 'other')).toEqual([])
})

it('counts what waits in full, in the workspace asked for or in all of them', () => {
  const counts = {
    items: [
      { workspace_id: 'acme', connection_id: 'github', count: 240 },
      { workspace_id: 'acme', connection_id: 'slack', count: 3 },
      { workspace_id: 'other', connection_id: 'github', count: 7 },
    ],
    rules: [{ workspace_id: 'other', count: 2 }],
  }
  expect(routingTotals(counts)).toEqual({ items: 250, rules: 2 })
  expect(routingTotals(counts, 'acme')).toEqual({ items: 243, rules: 0 })
  expect(routingTotals(undefined)).toEqual({ items: 0, rules: 0 })
})

it('puts an item where it is suggested, at the suggested level, with the reason shown', async () => {
  const { user, fetch, done } = await setup(1)

  expect(screen.getByText('like the other 5 from infra-terraform')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Make a rule from this' })).toHaveAttribute(
    'href',
    '/w/acme/sources/github?tab=routing&from=w1',
  )
  await user.click(screen.getByRole('button', { name: 'Sort it there' }))

  await waitFor(() => expect(done).toHaveBeenCalled())
  const request = fetch.mock.calls.map(([call]) => call).find((call) => call.method === 'POST')!
  expect(new URL(request.url).pathname).toBe('/api/v1/unrouted-items/w1/file')
  expect(await request.json()).toEqual({
    project_id: 'infra',
    level_rank: 20,
    at_least_project_level: true,
  })
})

it('accepts a rule into the workspace, saying who asked and what waits for it', async () => {
  const { user, fetch, done } = await setup(0)

  expect(
    screen.getByText('Marta Rossi wants to send items of GitHub acme-dev into Acme.'),
  ).toBeVisible()
  expect(screen.getByText(/3 items already wait for it/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Accept' }))

  await waitFor(() => expect(done).toHaveBeenCalled())
  const request = fetch.mock.calls.map(([call]) => call).find((call) => call.method === 'POST')!
  const url = new URL(request.url)
  expect(url.pathname).toBe('/api/v1/connections/github/routing-rules/r1/accept')
  // As it was seen.
  expect(url.searchParams.get('expected_updated_at')).toBe(at)
})

it('refuses a rule only as it was seen and while it waits', async () => {
  const { user, fetch, done } = await setup(0)

  await user.click(screen.getByRole('button', { name: 'Refuse' }))

  await waitFor(() => expect(done).toHaveBeenCalled())
  const request = fetch.mock.calls.map(([call]) => call).find((call) => call.method === 'DELETE')!
  const url = new URL(request.url)
  expect(url.pathname).toBe('/api/v1/connections/github/routing-rules/r1')
  expect(Object.fromEntries(url.searchParams)).toEqual({ expected_updated_at: at, pending: 'true' })
})

it('shows a rule changed since it was opened again instead of deciding on it', async () => {
  const { user, fetch, done } = await setup(0)
  fetch.mockImplementation(async () =>
    Response.json({ detail: 'This rule changed since you saw it' }, { status: 409 }),
  )

  await user.click(screen.getByRole('button', { name: 'Accept' }))

  expect(
    await screen.findByText('This rule changed since you opened it: here it is as it is now.'),
  ).toBeVisible()
  expect(done).not.toHaveBeenCalled()
})

it('never puts an item below the level its project has now', async () => {
  const item = { ...ROUTING.items[0]! }
  item.suggestion = { ...item.suggestion!, project_id: 'infra', level_rank: 10 }
  const { user, fetch, done } = await setup(0, { items: [item], rules: [], next_cursor: null })

  expect(screen.getByText('Restricted')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Sort it there' }))

  await waitFor(() => expect(done).toHaveBeenCalled())
  const request = fetch.mock.calls.map(([call]) => call).find((call) => call.method === 'POST')!
  expect(await request.json()).toEqual({
    project_id: 'infra',
    level_rank: 20,
    at_least_project_level: true,
  })
})

it('does not name the personal source of someone else', async () => {
  const rule = { ...ROUTING.rules[0]!, connection_name: null }
  await setup(0, { items: [], rules: [rule], next_cursor: null })

  expect(
    screen.getByText('Marta Rossi wants to send items of a personal source into Acme.'),
  ).toBeVisible()
})

it('names an item of the personal source of someone else as such', async () => {
  const item = { ...ROUTING.items[0]!, connection_name: null }
  await setup(0, { items: [item], rules: [], next_cursor: null })

  expect(screen.getByText(/^Acme · Personal source ·/)).toBeVisible()
  expect(screen.getByText(/^Personal source · infra-terraform ·/)).toBeVisible()
})

it('offers to refuse, unread, a rule beyond the access of the reader', async () => {
  const rule = {
    ...ROUTING.rules[0]!,
    hidden: true,
    rule: {
      ...ROUTING.rules[0]!.rule,
      conditions: { ...ROUTING.rules[0]!.rule.conditions, fields: {} },
    },
  }
  await setup(0, { items: [], rules: [rule], next_cursor: null })

  expect(screen.getByText(/is beyond your access, so it is not shown here/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Refuse' })).toBeVisible()
})

it('links an item to its source only at a web address', async () => {
  const item = { ...ROUTING.items[0]!, url: 'javascript:alert(1)' }
  await setup(0, { items: [item], rules: [], next_cursor: null })

  expect(screen.getByText('Update the VPC module')).toBeVisible()
  expect(screen.queryByRole('link', { name: /Update the VPC module/ })).toBeNull()
})

it('links an item to its source at a web address', async () => {
  const item = { ...ROUTING.items[0]!, url: 'https://github.com/acme/infra/pull/3' }
  await setup(0, { items: [item], rules: [], next_cursor: null })

  expect(screen.getByRole('link', { name: /Update the VPC module/ })).toHaveAttribute(
    'href',
    'https://github.com/acme/infra/pull/3',
  )
})
