import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Connection } from './api'
import { MakeInstanceSection } from './MakeInstance'

afterEach(() => vi.unstubAllGlobals())

const SHARED = { id: 'connection', scope: 'shared', workspace_id: 'ws' } as Connection

function setup(connection: Connection, instanceAdmin: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'user', is_instance_admin: instanceAdmin },
    workspaces: [],
  })
  const fetch = vi
    .fn<(request: Request) => Promise<Response>>()
    .mockResolvedValue(Response.json({ ...connection, scope: 'instance' }))
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={client}>
      <MakeInstanceSection connection={connection} />
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), fetch }
}

it('is offered to instance admins for a shared source only', () => {
  setup(SHARED, false)
  expect(screen.queryByRole('button', { name: /instance source/ })).toBeNull()
})

it('is not offered for a personal source', () => {
  setup({ ...SHARED, scope: 'personal' }, true)
  expect(screen.queryByRole('button', { name: /instance source/ })).toBeNull()
})

it('makes the source an instance one once confirmed', async () => {
  const { user, fetch } = setup(SHARED, true)

  await user.click(screen.getByRole('button', { name: 'Make it an instance source…' }))
  expect(screen.getByText(/only instance admins manage it/)).toBeVisible()
  expect(fetch).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Make it an instance source' }))

  await waitFor(() => expect(fetch).toHaveBeenCalled())
  const request = fetch.mock.calls[0]![0]
  expect([request.method, new URL(request.url).pathname]).toEqual([
    'POST',
    '/api/v1/connections/connection/make-instance',
  ])
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})
