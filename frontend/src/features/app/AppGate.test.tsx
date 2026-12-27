import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const SERVER = { id: '1', url: 'https://syna.example.com', person: 'anna@example.com' }
const web = window.fetch
const failure = (code: string) => Object.assign(new Error(code), { code })
const listening = () => ({ remove: () => {} })
const left = vi.fn<() => Promise<void>>()
let answers: Record<string, unknown>
let asked: string[]

beforeEach(() => {
  vi.resetModules()
  asked = []
  answers = {
    '/api/v1/instance': { app_contract: 1, app_offline: true, capabilities: [], upload_max_mb: 1 },
    '/api/v1/auth/me': { user: { id: 'u', name: 'Anna', language: 'en' }, workspaces: [] },
  }
  left.mockReset().mockResolvedValue()
  const done = () => Promise.resolve()
  const Offline = {
    left,
    allow: done,
    save: done,
    forget: done,
    challenge: done,
    read: () => Promise.reject(failure('expired')),
    unconfirmed: () => Promise.resolve({}),
  }
  const Servers = {
    token: () => Promise.resolve({ token: 'one' }),
    look: () => Promise.reject(failure('unreachable')),
    addListener: listening,
  }
  const Phone = {
    waiting: () => Promise.resolve({ items: [] }),
    link: () => Promise.resolve({}),
    addListener: listening,
  }
  Object.assign(window, {
    synaApp: { server: SERVER },
    Capacitor: { Plugins: { Offline, Servers, Phone } },
  })
  window.fetch = (input) => {
    const path = new URL(input instanceof Request ? input.url : input).pathname
    asked.push(path)
    if (!navigator.onLine) return Promise.reject(new TypeError('Load failed'))
    const answer = answers[path]
    return Promise.resolve(Response.json(answer ?? {}, { status: answer ? 200 : 404 }))
  }
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  window.fetch = web
  for (const name of ['synaApp', 'Capacitor', 'synaOffline', 'synaWaiting'])
    Reflect.deleteProperty(window, name)
})

async function show() {
  await import('@/lib/server')
  const { createQueryClient, Providers } = await import('@/app/providers')
  const { AppGate } = await import('./AppGate')
  const client = createQueryClient()
  function Page() {
    const text = useQuery({ queryKey: ['pages', 'one'], queryFn: () => 'Secret words' }).data
    return <p>{text}</p>
  }
  render(
    <QueryClientProvider client={client}>
      <Providers queryClient={client}>
        <MemoryRouter>
          <AppGate>
            <Page />
          </AppGate>
        </MemoryRouter>
      </Providers>
    </QueryClientProvider>,
  )
  await screen.findByText('Secret words')
  await waitFor(() => expect(client.getQueryData(['me'])).toBeTruthy())
  return client
}

it('closes the page and forgets what it had read once the days are over', async () => {
  const client = await show()
  client.setQueryData(['pages', 'closed'], 'More words')
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  left.mockRejectedValue(failure('expired'))
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  await waitFor(() => expect(screen.queryByText('Secret words')).toBeNull())
  expect(screen.getByRole('heading')).toHaveTextContent('syna.example.com')
  await waitFor(() => expect(client.getQueryData(['me'])).toBeUndefined())
  expect(client.getQueriesData({ queryKey: ['pages'] })).toEqual([])
})

it('asks again every few minutes whether it may keep anything, and forgets when not', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const client = await show()
  client.setQueryData(['pages', 'closed'], 'More words')
  const count = () => asked.filter((path) => path === '/api/v1/instance').length
  const before = count()
  answers['/api/v1/instance'] = { ...(answers['/api/v1/instance'] as object), app_offline: false }
  await act(() => vi.advanceTimersByTimeAsync(5 * 60_000))
  expect(count()).toBeGreaterThan(before)
  await waitFor(() => expect(client.getQueryData(['pages', 'closed'])).toBeUndefined())
  expect(screen.getByText('Secret words')).toBeInTheDocument()
})
