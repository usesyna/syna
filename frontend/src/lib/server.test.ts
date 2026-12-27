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

async function load(server: typeof SERVER | null = SERVER, more: object = {}) {
  vi.resetModules()
  const Servers = { token, ...more }
  Object.assign(window, { synaApp: { server }, Capacitor: { Plugins: { Servers } } })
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

  it('sends nothing again when there is no other token', async () => {
    await load()
    token
      .mockResolvedValueOnce({ token: 'one' })
      .mockRejectedValueOnce(Object.assign(new Error(), { code: 'signed_out' }))
    network.mockResolvedValueOnce(Response.json({ code: 'auth.invalid_token' }, { status: 401 }))
    expect((await fetch('/api/v1/files', { method: 'POST', body: 'x' })).status).toBe(401)
    expect(network).toHaveBeenCalledTimes(1)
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

  it('remembers when the sign-in is only too old', async () => {
    const { signInExpired } = await load()
    token.mockRejectedValue(Object.assign(new Error(), { code: 'app.sign_in_expired' }))
    network.mockResolvedValue(Response.json({}, { status: 401 }))
    expect((await fetch('/api/v1/auth/me')).status).toBe(401)
    expect(signInExpired()).toBe(true)
    token.mockRejectedValue(Object.assign(new Error(), { code: 'signed_out' }))
    await fetch('/api/v1/auth/me')
    expect(signInExpired()).toBe(false)
  })

  it('hands a large file over in pieces and opens it once', async () => {
    const write = vi.fn().mockResolvedValue({ file: 'f1' })
    const open = vi.fn().mockResolvedValue(undefined)
    await load(SERVER, { write, open })
    const bytes = new Uint8Array((1 << 20) * 2 + 5).map((_, index) => index % 251)
    network.mockResolvedValue({ blob: () => Promise.resolve(new Blob([bytes])) } as Response)
    const link = document.createElement('a')
    Object.assign(link, { href: 'blob:http://localhost/1', download: 'export.zip' })
    link.click()
    await vi.waitFor(() => expect(open).toHaveBeenCalledWith({ name: 'export.zip', file: 'f1' }))
    const calls = write.mock.calls.map(([options]) => options as { file?: string; data: string })
    expect(calls.map((call) => call.file)).toEqual([undefined, 'f1', 'f1'])
    const back = calls.map((call) => atob(call.data)).join('')
    expect(back).toHaveLength(bytes.length)
    expect(back.charCodeAt(bytes.length - 1)).toBe(bytes[bytes.length - 1])
    expect(back.charCodeAt(1 << 20)).toBe(bytes[1 << 20])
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

describe('an upload in the app', () => {
  /** A request that answers with what the test says, one answer for each time it is sent. */
  const answers: { status: number; body: object }[] = []
  const sent: { url: string; headers: Record<string, string>; body: unknown }[] = []
  class Xhr extends EventTarget {
    readyState = 0
    status = 0
    responseType = ''
    responseText = ''
    withCredentials = true
    upload = new EventTarget()
    private to = ''
    private given: Record<string, string> = {}
    // As in a browser, it takes its place among the listeners when it is set.
    set onload(listener: () => void) {
      this.addEventListener('load', listener)
    }
    open(_method: string, url: string) {
      Object.assign(this, { to: url, given: {}, readyState: 1, status: 0, responseText: '' })
    }
    setRequestHeader(name: string, value: string) {
      this.given[name] = value
    }
    send(body: unknown) {
      sent.push({ url: this.to, headers: this.given, body })
      const answer = answers.shift()
      if (!answer) return
      queueMicrotask(() => {
        Object.assign(this, { readyState: 4, status: answer.status })
        this.responseText = JSON.stringify(answer.body)
        for (const type of ['readystatechange', 'load', 'loadend'])
          this.dispatchEvent(new Event(type))
      })
    }
    abort() {}
  }

  async function upload() {
    const request = new XMLHttpRequest()
    const heard: string[] = []
    for (const type of ['load', 'error', 'abort', 'loadend'])
      request.addEventListener(type, () => heard.push(`${type} ${request.status}`))
    const onload = vi.fn()
    request.onload = onload
    request.open('POST', '/api/v1/files')
    request.setRequestHeader('X-Name', 'plan.pdf')
    request.send('body')
    return { request, heard, onload }
  }

  beforeEach(async () => {
    answers.length = sent.length = 0
    window.XMLHttpRequest = Xhr as unknown as typeof XMLHttpRequest
    await load()
  })

  it('goes out again with another token, and the page hears only of that answer', async () => {
    token.mockResolvedValueOnce({ token: 'one' }).mockResolvedValueOnce({ token: 'two' })
    answers.push(
      { status: 401, body: { code: 'auth.invalid_token' } },
      { status: 201, body: { id: 'f' } },
    )
    const { heard, onload } = await upload()
    await vi.waitFor(() => expect(heard).toEqual(['load 201', 'loadend 201']))
    expect(onload).toHaveBeenCalledTimes(1)
    expect(token).toHaveBeenLastCalledWith({ refused: 'one' })
    expect(sent.map((one) => one.headers)).toEqual([
      { 'X-Name': 'plan.pdf', Authorization: 'Bearer one' },
      { 'X-Name': 'plan.pdf', Authorization: 'Bearer two' },
    ])
    expect(sent[1]).toMatchObject({ url: 'https://syna.example.com/api/v1/files', body: 'body' })
  })

  it.each(['signed_out', 'app.sign_in_expired'])(
    'goes out once when there is no other token: %s',
    async (code) => {
      token
        .mockResolvedValueOnce({ token: 'one' })
        .mockRejectedValueOnce(Object.assign(new Error(), { code }))
      answers.push({ status: 401, body: { code: 'auth.invalid_token' } })
      const { heard, onload } = await upload()
      await vi.waitFor(() => expect(heard).toEqual(['load 401', 'loadend 401']))
      expect(onload).toHaveBeenCalledTimes(1)
      expect(sent).toHaveLength(1)
    },
  )

  it('stops at the second refusal', async () => {
    const refused = { status: 401, body: { code: 'auth.invalid_token' } }
    answers.push(refused, refused)
    const { heard } = await upload()
    await vi.waitFor(() => expect(heard).toEqual(['load 401', 'loadend 401']))
    expect(sent).toHaveLength(2)
  })

  it('can be stopped while it waits for another token', async () => {
    answers.push({ status: 401, body: { code: 'auth.invalid_token' } })
    token.mockResolvedValueOnce({ token: 'one' })
    let arrive: (value: { token: string }) => void = () => {}
    token.mockReturnValueOnce(new Promise((resolve) => (arrive = resolve)))
    const { request, heard } = await upload()
    await vi.waitFor(() => expect(token).toHaveBeenCalledTimes(2))
    request.abort()
    arrive({ token: 'two' })
    await new Promise((resolve) => setTimeout(resolve))
    expect(heard.map((one) => one.split(' ')[0])).toEqual(['abort', 'loadend'])
    expect(sent).toHaveLength(1)
  })
})
