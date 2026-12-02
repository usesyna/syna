import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Connection, ReroutePlan } from './api'
import { RerouteNote } from './Reroute'

afterEach(() => vi.unstubAllGlobals())

const PLAN: ReroutePlan = {
  checked: 9,
  groups: [
    {
      workspace_id: 'ws',
      source_project_id: 'general',
      target_project_id: 'infra',
      level_rank: 15,
      item_ids: ['one', 'two', 'three'],
      examples: ['Deploy notes', 'Cache rollout'],
    },
    {
      workspace_id: 'ws',
      source_project_id: 'infra',
      target_project_id: 'general',
      level_rank: 15,
      item_ids: ['four'],
      examples: ['Old ticket'],
    },
  ],
  more: 0,
  elsewhere: 1,
  kept: 0,
}

function setup(plan: ReroutePlan, refuse?: string, failOnce?: string) {
  let failed = false
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'user' }, workspaces: [{ id: 'ws' }] })
  client.setQueryData(queryKeys.projects('ws'), [
    { id: 'general', name: 'General', role: 'editor' },
    { id: 'infra', name: 'Infrastructure', role: 'editor' },
  ])
  client.setQueryData(queryKeys.levels('ws'), [{ rank: 15, name: 'Team only' }])
  const fetch = vi.fn<(request: Request) => Promise<Response>>((request) => {
    if (failOnce && !failed && request.url.includes(`/${failOnce}/`)) {
      failed = true
      return Promise.reject(new TypeError('Failed to fetch'))
    }
    return Promise.resolve(
      new URL(request.url).pathname.endsWith('/reroute')
        ? Response.json(plan)
        : refuse && request.url.includes(`/${refuse}/`)
          ? Response.json(
              { detail: 'Refused', code: 'memory.move_evidence', params: {} },
              { status: 409 },
            )
          : Response.json({ moved: request.url.includes('/general/') ? 3 : 1 }),
    )
  })
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={client}>
      <RerouteNote connection={{ id: 'connection' } as Connection} />
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), fetch }
}

it('says re-routing stays within a workspace when nothing would move', async () => {
  const { fetch } = setup({ ...PLAN, groups: [] })

  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  expect(await screen.findByText(/an item never moves from one workspace/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Re-route…' })).toBeNull()
})

it('moves each group with the move of imports once confirmed', async () => {
  const { user, fetch } = setup(PLAN)
  expect(
    await screen.findByText(
      'With the rules as they are now, 4 imported items would go to another project of their workspace.',
    ),
  ).toBeVisible()

  await user.click(screen.getByRole('button', { name: 'Re-route…' }))

  expect(screen.getByText('3 items from General to Infrastructure, at Team only')).toBeVisible()
  expect(screen.getByText('1 item from Infrastructure to General, at Team only')).toBeVisible()
  expect(screen.getByText('Deploy notes, Cache rollout')).toBeVisible()
  expect(
    screen.getByText('1 stays where it is: the rules now send it to another workspace.'),
  ).toBeVisible()
  // The plan is the confirmation: one step.
  expect(screen.getByText(/^Move 4 items\?/)).toBeVisible()
  expect(fetch).toHaveBeenCalledTimes(1)

  await user.click(screen.getByRole('button', { name: /^Move$/ }))

  const moves = () =>
    fetch.mock.calls.map(([request]) => request).filter((request) => request.method === 'POST')
  await waitFor(() => expect(moves()).toHaveLength(2))
  expect(moves().map((request) => new URL(request.url).pathname)).toEqual([
    '/api/v1/projects/general/memory/items/move',
    '/api/v1/projects/infra/memory/items/move',
  ])
  expect(await Promise.all(moves().map((request) => request.json()))).toEqual([
    { item_ids: ['one', 'two', 'three'], level_rank: 15, target_project_id: 'infra' },
    { item_ids: ['four'], level_rank: 15, target_project_id: 'general' },
  ])
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('moves what it can and says what stays and why, without offering the same move again', async () => {
  const { user, fetch } = setup(PLAN, 'infra')
  await user.click(await screen.findByRole('button', { name: 'Re-route…' }))
  await user.click(screen.getByRole('button', { name: /^Move$/ }))

  expect(await screen.findByText('3 items moved. These stay where they are:')).toBeVisible()
  expect(screen.getByText('1 item from Infrastructure to General, at Team only')).toBeVisible()
  expect(screen.getByText(/must stay with their evidence/)).toBeVisible()
  expect(screen.queryByText(/from General to Infrastructure/)).toBeNull()
  expect(screen.queryByRole('button', { name: /^Move$/ })).toBeNull()
  const posts = fetch.mock.calls.filter(([request]) => request.method === 'POST')
  expect(posts).toHaveLength(2)
  const [close] = screen
    .getAllByRole('button', { name: 'Close' })
    .filter((button) => button.textContent === 'Close')
  await user.click(close!)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('goes on with the groups left when the move is tried again after a failure', async () => {
  const { user, fetch } = setup(PLAN, undefined, 'infra')
  await user.click(await screen.findByRole('button', { name: 'Re-route…' }))
  await user.click(screen.getByRole('button', { name: /^Move$/ }))
  await waitFor(() => expect(screen.getByRole('button', { name: /^Move$/ })).toBeEnabled())

  await user.click(screen.getByRole('button', { name: /^Move$/ }))

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const moves = fetch.mock.calls
    .map(([request]) => request)
    .filter((request) => request.method === 'POST')
    .map((request) => new URL(request.url).pathname)
  // The first group moved once; only the one that failed is tried again.
  expect(moves).toEqual([
    '/api/v1/projects/general/memory/items/move',
    '/api/v1/projects/infra/memory/items/move',
    '/api/v1/projects/infra/memory/items/move',
  ])
})
