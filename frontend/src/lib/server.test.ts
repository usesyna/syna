import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const SERVER = { id: '1', url: 'https://syna.example.com', person: 'anna@example.com' }
const web = {
  fetch: window.fetch,
  WebSocket: window.WebSocket,
  XMLHttpRequest: window.XMLHttpRequest,
  click: HTMLAnchorElement.prototype.click,
}
const token = vi.fn<(options: { refused?: string }) => Promise<{ token: string }>>()
const network = vi.fn<typeof fetch>()

async function load(server: typeof SERVER | null = SERVER) {
  vi.resetModules()
  Object.assign(window, { synaApp: { server }, Capacitor: { Plugins: { Servers: { token } } } })
  window.fetch = network
  return import('./server')
}

const authorization = (call: number) =>
  new Headers(network.mock.calls[call]?.[1]?.headers).get('Authorization')

beforeEach(() => {
  token.mockReset().mockResolvedValue({ token: 'one' })
  network.mockReset().mockImplementation(() => Promise.resolve(Response.json({})))
})

afterEach(() => {
  const { click, ...rest } = web
  Object.assign(window, rest)
  HTMLAnchorElement.prototype.click = click
  Reflect.deleteProperty(window, 'synaApp')
  Reflect.deleteProperty(window, 'Capacitor')
})

describe('on the web', () => {
  it('changes nothing', async () => {
    vi.resetModules()
    const { inApp, serverOrigin } = await import('./server')
    expect(inApp).toBe(false)
    expect(serverOrigin).toBe(window.location.origin)
    expect(window.fetch).toBe(web.fetch)
    expect(window.WebSocket).toBe(web.WebSocket)
    expect(window.XMLHttpRequest).toBe(web.XMLHttpRequest)
  })
})

describe('in the app', () => {
  it('sends requests to the server with the token and without cookies', async () => {
    await load()
    await fetch('/api/v1/pages?x=1', { method: 'POST', body: '{}', credentials: 'include' })
    expect(network.mock.calls[0]?.[0]).toBe('https://syna.example.com/api/v1/pages?x=1')
    expect(network.mock.calls[0]?.[1]?.credentials).toBe('omit')
    expect(authorization(0)).toBe('Bearer one')
  })

  it('leaves alone what is not of the server', async () => {
    await load()
    await fetch('https://elsewhere.example.com/api/v1/x')
    expect(token).not.toHaveBeenCalled()
    expect(network.mock.calls[0]?.[0]).toBe('https://elsewhere.example.com/api/v1/x')
  })

  it('asks for another token when the server refuses the one it had', async () => {
    await load()
    token.mockResolvedValueOnce({ token: 'one' }).mockResolvedValueOnce({ token: 'two' })
    network.mockResolvedValueOnce(Response.json({ code: 'auth.invalid_token' }, { status: 401 }))
    expect((await fetch('/api/v1/auth/me')).status).toBe(200)
    expect(token).toHaveBeenLastCalledWith({ refused: 'one' })
    expect(authorization(1)).toBe('Bearer two')
  })

  it('sends a wrong password once', async () => {
    await load()
    network.mockResolvedValueOnce(Response.json({ code: 'auth.invalid_code' }, { status: 401 }))
    expect((await fetch('/api/v1/auth/two-step', { method: 'POST' })).status).toBe(401)
    expect(network).toHaveBeenCalledTimes(1)
  })

  it('lets the server answer a device that is signed out', async () => {
    await load()
    token.mockRejectedValue(Object.assign(new Error(), { code: 'signed_out' }))
    await fetch('/api/v1/auth/me')
    expect(authorization(0)).toBeNull()
  })

  it('tells apart a server that refuses the app and one that does not answer', async () => {
    await load()
    token.mockRejectedValueOnce(Object.assign(new Error(), { code: 'app.disabled' }))
    const refused = await fetch('/api/v1/auth/me')
    expect([refused.status, await refused.json()]).toEqual([403, { code: 'app.disabled' }])
    network.mockResolvedValueOnce(Response.json({ code: 'auth.invalid_token' }, { status: 401 }))
    token
      .mockResolvedValueOnce({ token: 'one' })
      .mockRejectedValueOnce(Object.assign(new Error(), { code: 'app.disabled' }))
    expect((await fetch('/api/v1/auth/me')).status).toBe(403)
    token.mockRejectedValueOnce(Object.assign(new Error(), { code: 'unreachable' }))
    await expect(fetch('/api/v1/auth/me')).rejects.toThrow(TypeError)
  })

  it('opens a socket with a ticket for its path and passes on what arrives', async () => {
    const opened: { url: string; protocols: string[]; onmessage?: (event: unknown) => void }[] = []
    window.WebSocket = class {
      onmessage?: (event: unknown) => void
      constructor(
        readonly url: string,
        readonly protocols: string[],
      ) {
        opened.push(this)
      }
    } as unknown as typeof WebSocket
    await load()
    network.mockResolvedValue(Response.json({ ticket: 'abc' }))
    const socket = new WebSocket('ws://localhost:3000/api/v1/realtime?cursor=9')
    const received = vi.fn()
    socket.onmessage = received
    await vi.waitFor(() => expect(opened).toHaveLength(1))
    expect(network.mock.calls[0]?.[0]).toBe(
      'https://syna.example.com/api/v1/auth/app/socket-tickets',
    )
    const body = network.mock.calls[0]?.[1]?.body as ArrayBuffer
    expect(JSON.parse(new TextDecoder().decode(body))).toEqual({ path: '/realtime' })
    expect(opened[0]).toMatchObject({
      url: 'wss://syna.example.com/api/v1/realtime?cursor=9',
      protocols: ['syna', 'syna.ticket.abc'],
    })
    opened[0]!.onmessage!({ data: 'hello' })
    expect(received).toHaveBeenCalledWith(expect.objectContaining({ data: 'hello' }))
  })

  it('closes a socket as signed out when the device is', async () => {
    await load()
    network.mockResolvedValue(Response.json({}, { status: 401 }))
    const code = await new Promise((resolve) => {
      new WebSocket('ws://localhost:3000/api/v1/realtime').onclose = (event) => resolve(event.code)
    })
    expect(code).toBe(4401)
  })
})
