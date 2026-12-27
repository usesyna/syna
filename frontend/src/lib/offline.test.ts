import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const SERVER = { id: '1', url: 'https://syna.example.com', person: 'anna@example.com' }
const PAGE = '/api/v1/pages/0b6f1a52-8d0f-4c1e-9a77-1f0a5b8c2d3e'
const web = window.fetch
const network = vi.fn<typeof fetch>()
const failure = (code: string) => Object.assign(new Error(code), { code })
const later = () => new Promise((resolve) => setTimeout(resolve, 0))

/** The native side: what it keeps, and what it was asked in order. */
function phone() {
  const kept = new Map<string, { body: string; at: number }>()
  const calls: string[] = []
  return {
    kept,
    calls,
    allow: vi.fn(({ on }: { on: boolean }) => {
      calls.push(`allow ${on}`)
      if (!on) kept.clear()
      return Promise.resolve()
    }),
    save: vi.fn(({ address, body }: { address: string; body: string }) => {
      calls.push(`save ${address}`)
      kept.set(address, { body, at: 1000 })
      return Promise.resolve()
    }),
    read: vi.fn(({ address }: { address: string }) => {
      const found = kept.get(address)
      return found ? Promise.resolve(found) : Promise.reject(failure('nothing'))
    }),
    forget: vi.fn(({ address }: { address: string }) => {
      calls.push(`forget ${address}`)
      kept.delete(address)
      return Promise.resolve()
    }),
    challenge: vi.fn(() => {
      calls.push('challenge')
      return Promise.resolve()
    }),
    left: vi.fn(() => Promise.resolve()),
    unconfirmed: vi.fn<() => Promise<{ address?: string }>>(() => Promise.resolve({})),
  }
}

let native: ReturnType<typeof phone>
const look = vi.fn()
const token = vi.fn(() => Promise.resolve({ token: 'one' }))

beforeEach(async () => {
  vi.resetModules()
  native = phone()
  look.mockReset().mockRejectedValue(failure('unreachable'))
  const Servers = { token, look }
  const Plugins = { Servers, Offline: native }
  Object.assign(window, { synaApp: { server: SERVER }, Capacitor: { Plugins } })
  window.fetch = network
  network
    .mockReset()
    .mockImplementation((input) =>
      Promise.resolve(
        Response.json(
          String(input).endsWith('/instance')
            ? { app_offline: true, auth_providers: [{ id: 'x' }], mcp_url: 'https://mcp' }
            : { of: String(input) },
        ),
      ),
    )
  await import('./server')
})

afterEach(() => {
  vi.useRealTimers()
  window.fetch = web
  for (const name of ['synaApp', 'Capacitor', 'synaOffline']) Reflect.deleteProperty(window, name)
})

const gone = () => network.mockRejectedValue(new TypeError('Load failed'))

it('keeps nothing before the server says it may, and then what was read meanwhile', async () => {
  await fetch(PAGE)
  await later()
  expect(native.save).not.toHaveBeenCalled()
  await fetch('/api/v1/instance')
  await vi.waitFor(() => expect(native.save).toHaveBeenCalledTimes(2))
  expect(native.calls[0]).toBe('challenge')
  expect(JSON.parse(native.kept.get('GET /api/v1/instance')!.body)).toMatchObject({
    auth_providers: [],
    mcp_url: null,
  })
})

it('erases and keeps nothing when the server does not allow it', async () => {
  network.mockResolvedValueOnce(Response.json({ app_offline: false }))
  await fetch('/api/v1/instance')
  await fetch(PAGE)
  await later()
  expect(native.calls).toEqual(['challenge', 'allow false'])
})

it('gives back what was kept, and says since when, only while the server is away', async () => {
  const { isAway, onBack } = await import('./offline')
  const back = vi.fn()
  onBack(back)
  await fetch('/api/v1/instance')
  await fetch(PAGE)
  await vi.waitFor(() => expect(native.kept.has(`GET ${PAGE}`)).toBe(true))
  gone()
  expect(await (await fetch(PAGE)).json()).toEqual({ of: SERVER.url + PAGE })
  expect(isAway()).toBe(true)
  await expect(fetch('/api/v1/workspaces')).rejects.toThrow()
  await expect(fetch(PAGE, { method: 'PATCH', body: '{}' })).rejects.toThrow()
  expect(back).not.toHaveBeenCalled()
  native.calls.length = 0
  network.mockImplementation(() => Promise.resolve(Response.json({})))
  await fetch(PAGE)
  await vi.waitFor(() => expect(native.calls).toEqual(['challenge', `save GET ${PAGE}`]))
  expect(isAway()).toBe(false)
  expect(back).toHaveBeenCalledTimes(1)
})

it('does not take an error of the server for its absence', async () => {
  const { isAway } = await import('./offline')
  native.kept.set(`GET ${PAGE}`, { body: '{}', at: 1 })
  for (const answer of [
    Response.json({ code: 'internal' }, { status: 500 }),
    Response.json({ code: 'ai.unavailable' }, { status: 502 }),
  ]) {
    network.mockResolvedValueOnce(answer)
    expect(await fetch(PAGE)).toBe(answer)
  }
  // An answer without its headers looks like no answer to the page, not to the native side.
  look.mockResolvedValue({})
  gone()
  await expect(fetch(PAGE)).rejects.toThrow()
  expect(isAway()).toBe(false)
})

it('takes a proxy that waits for the server for its absence', async () => {
  const { isAway } = await import('./offline')
  native.kept.set(`GET ${PAGE}`, { body: '{"kept":true}', at: 1 })
  network.mockResolvedValueOnce(new Response('<html>', { status: 502 }))
  expect(await (await fetch(PAGE)).json()).toEqual({ kept: true })
  expect(isAway()).toBe(true)
})

it('erases everything when the page hears that the session ended', async () => {
  const { signedOut } = await import('./server')
  await fetch('/api/v1/instance')
  await fetch(PAGE)
  signedOut()
  await vi.waitFor(() => expect(native.calls.at(-1)).toBe('allow false'))
  expect(token).toHaveBeenLastCalledWith({ refused: 'one' })
  expect(native.kept.size).toBe(0)
})

it('forgets what the server no longer gives', async () => {
  network.mockResolvedValueOnce(Response.json({ code: 'not_found' }, { status: 404 }))
  await fetch(PAGE)
  await vi.waitFor(() => expect(native.calls).toContain(`forget GET ${PAGE}`))
})

it('confirms the last ones alone, slowly, and stops at one that stays', async () => {
  vi.useFakeTimers()
  native.unconfirmed
    .mockResolvedValueOnce({ address: `GET ${PAGE}` })
    .mockResolvedValue({ address: `GET ${PAGE}/children` })
  await fetch('/api/v1/instance')
  const asked = () => network.mock.calls.map(([to]) => String(to).replace(SERVER.url, ''))
  await vi.advanceTimersByTimeAsync(2900)
  expect(asked()).toEqual(['/api/v1/instance'])
  await vi.advanceTimersByTimeAsync(60_000)
  expect(asked()).toEqual(['/api/v1/instance', PAGE, `${PAGE}/children`])
})

it('names what is read and nothing that manages or opens something', async () => {
  const { keptAs } = await import('./offline')
  const id = '0b6f1a52-8d0f-4c1e-9a77-1f0a5b8c2d3e'
  expect(keptAs('GET', '/api/v1/me/home?workspace_id=1', null)).toBe(
    'GET /api/v1/me/home?workspace_id=1',
  )
  expect(keptAs('POST', `/api/v1/databases/${id}/query`, '{"a":1}')).toBe(
    `POST /api/v1/databases/${id}/query\n{"a":1}`,
  )
  for (const path of [
    'instance/settings',
    'admin/users',
    'auth/sessions',
    'me/tokens',
    'capture/tokens',
    `workspaces/${id}/invitations`,
    `workspaces/${id}/audit`,
    `workspaces/${id}/connections`,
    `pages/${id}/export`,
    `pages/${id}/share`,
  ])
    expect(keptAs('GET', `/api/v1/${path}`, null)).toBeNull()
  expect(keptAs('PATCH', `/api/v1/pages/${id}`, '{}')).toBeNull()
})

it('gives back nothing until the round that hides it has begun, nor when it cannot begin', async () => {
  await fetch('/api/v1/instance')
  await fetch(PAGE)
  await vi.waitFor(() => expect(native.kept.has(`GET ${PAGE}`)).toBe(true))
  gone()
  await fetch(PAGE)
  // The server is back for one answer, and the phone is slow to begin the round.
  let begin = () => {}
  native.challenge.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        begin = () => {
          native.kept.clear()
          resolve()
        }
      }),
  )
  network.mockResolvedValueOnce(Response.json({}))
  await fetch('/api/v1/workspaces')
  const read = fetch(PAGE)
  await later()
  native.read.mockClear()
  begin()
  await expect(read).rejects.toThrow()

  native.kept.set(`GET ${PAGE}`, { body: '{}', at: 1 })
  expect((await fetch(PAGE)).ok).toBe(true)
  native.challenge.mockRejectedValueOnce(failure('failed'))
  network.mockResolvedValueOnce(Response.json({}))
  await fetch('/api/v1/workspaces')
  await expect(fetch(PAGE)).rejects.toThrow()
  // Allowed again by the server, the round that could not begin does.
  native.challenge.mockRejectedValueOnce(failure('failed'))
  network.mockResolvedValueOnce(Response.json({}))
  await fetch('/api/v1/workspaces')
  await later()
  native.calls.length = 0
  network.mockResolvedValueOnce(Response.json({ app_offline: true }))
  await fetch('/api/v1/instance')
  await vi.waitFor(() => expect(native.calls).toContain('allow true'))
  expect(native.calls.slice(-2)).toEqual(['challenge', 'allow true'])
  expect((await fetch(PAGE)).ok).toBe(true)
})

it('closes also what is on screen when the days are over, with the app open or on return', async () => {
  vi.useFakeTimers()
  vi.resetModules()
  Reflect.deleteProperty(window, 'synaOffline')
  window.fetch = network
  await import('./server')
  const { useExpired } = await import('./offline')
  const { act, renderHook } = await import('@testing-library/react')
  const { result } = renderHook(() => useExpired())
  await fetch('/api/v1/instance')
  gone()
  await fetch('/api/v1/instance').catch(() => {})
  await act(() => vi.advanceTimersByTimeAsync(120_000))
  expect(result.current).toBe(false)
  native.left.mockRejectedValue(failure('expired'))
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(result.current).toBe(true)
  native.left.mockResolvedValue(undefined)
  network.mockImplementation(() => Promise.resolve(Response.json({ app_offline: true })))
  await act(() => fetch('/api/v1/instance'))
  expect(result.current).toBe(false)
  native.left.mockRejectedValue(failure('expired'))
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(0)
  })
  expect(result.current).toBe(true)
})

it('empties the memory too when the server turns it off', async () => {
  const { onForget } = await import('./offline')
  const dropped = vi.fn()
  await fetch('/api/v1/instance')
  await vi.waitFor(() => expect(native.calls).toContain('allow true'))
  onForget(dropped)
  expect(dropped).not.toHaveBeenCalled()
  network.mockResolvedValueOnce(Response.json({ app_offline: false }))
  await fetch('/api/v1/instance')
  await vi.waitFor(() => expect(dropped).toHaveBeenCalledTimes(1))
})

it('keeps the people without what manages them', async () => {
  const people = '/api/v1/workspaces/0b6f1a52-8d0f-4c1e-9a77-1f0a5b8c2d3e/members'
  await fetch('/api/v1/instance')
  const anna = { user_id: '1', name: 'Anna', status: 'active' }
  const more = { email: 'anna@example.com', clearance_rank: 30, all_projects: false }
  network.mockResolvedValueOnce(Response.json([{ ...anna, ...more, joined_at: '2026-01-01' }]))
  await fetch(people)
  await vi.waitFor(() => expect(native.kept.has(`GET ${people}`)).toBe(true))
  expect(JSON.parse(native.kept.get(`GET ${people}`)!.body)).toEqual([
    { ...anna, email: '', clearance_rank: 0, all_projects: true, joined_at: null },
  ])
})

// Each was read against what the server gives an administrator: a new one is, before it is added.
it('keeps these addresses of the server and no other', async () => {
  const { keptAs } = await import('./offline')
  const { default: api } = await import('../../../backend/openapi.json')
  const id = '0b6f1a52-8d0f-4c1e-9a77-1f0a5b8c2d3e'
  const kept = Object.entries(api.paths).flatMap(([path, methods]) =>
    Object.keys(methods)
      .map((method) => method.toUpperCase())
      .filter((method) => keptAs(method, path.replace(/\{\w+\}/g, id), null))
      .map((method) => `${method} ${path.replace('/api/v1/', '').replace(/\{\w+\}/g, '*')}`),
  )
  expect(kept.sort()).toMatchInlineSnapshot(`
    [
      "GET auth/me",
      "GET capture/inbox",
      "GET conversations/*",
      "GET conversations/*/members",
      "GET conversations/*/messages",
      "GET conversations/*/pins",
      "GET database-rows/*",
      "GET database-views/*",
      "GET databases/*",
      "GET databases/*/views",
      "GET global-messages/conversations",
      "GET global-messages/conversations/*",
      "GET global-messages/conversations/*/messages",
      "GET global-messages/conversations/*/pins",
      "GET instance",
      "GET me/home",
      "GET me/sidebar",
      "GET me/sidebar/contents",
      "GET me/tasks",
      "GET me/tasks/counts",
      "GET me/tasks/feed",
      "GET messages/*",
      "GET messages/*/references",
      "GET messages/*/thread",
      "GET notifications/settings",
      "GET pages/*",
      "GET pages/*/children",
      "GET pages/*/content",
      "GET pages/*/living-blocks",
      "GET pages/*/references",
      "GET projects/*",
      "GET projects/*/home",
      "GET projects/*/pages",
      "GET projects/*/private-pages",
      "GET rows/*/conversation",
      "GET synced-blocks/*",
      "GET workspaces",
      "GET workspaces/*",
      "GET workspaces/*/channels",
      "GET workspaces/*/conversations",
      "GET workspaces/*/databases",
      "GET workspaces/*/emoji",
      "GET workspaces/*/favourites",
      "GET workspaces/*/levels",
      "GET workspaces/*/members",
      "GET workspaces/*/mention-groups",
      "GET workspaces/*/projects",
      "GET workspaces/*/sidebar",
      "GET workspaces/*/threads",
      "POST databases/*/calculations",
      "POST databases/*/query",
    ]
  `)
})
