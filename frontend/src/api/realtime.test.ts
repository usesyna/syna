import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RESYNC, RealtimeClient } from './realtime'

class FakeSocket {
  static OPEN = 1
  readyState = 1
  sent: string[] = []
  closedWith: number | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number; reason: string }) => void) | null = null
  onerror: (() => void) | null = null
  constructor(readonly url: string) {}
  send(text: string) {
    this.sent.push(text)
  }
  close(code = 1000) {
    this.closedWith = code
  }
  frame(type: string, data: unknown, seq: number | null = null) {
    this.onmessage?.({ data: JSON.stringify({ type, seq, at: null, workspace_id: null, data }) })
  }
  drop(code: number, reason = '') {
    this.onclose?.({ code, reason })
  }
}

function setup() {
  const sockets: FakeSocket[] = []
  const signedOut = vi.fn()
  const client = new RealtimeClient({
    url: () => 'ws://test/api/v1/realtime',
    onSignedOut: signedOut,
    createSocket: (url) => {
      const socket = new FakeSocket(url)
      sockets.push(socket)
      return socket as unknown as WebSocket
    },
  })
  return { client, sockets, signedOut }
}

describe('RealtimeClient', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('WebSocket', FakeSocket)
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('tracks the cursor and resumes from it after a drop', () => {
    const { client, sockets } = setup()
    const created = vi.fn()
    client.on('message.created', (frame) => created(frame.data))
    client.start('startup cursor')
    expect(sockets[0]!.url).toBe('ws://test/api/v1/realtime?cursor=startup%20cursor')
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: true, heartbeat_interval: 20 }, 10)
    expect(client.status).toBe('open')
    sockets[0]!.frame('message.created', { id: 'm1' }, 11)
    sockets[0]!.frame('typing', { user_id: 'u2' })
    expect(created).toHaveBeenCalledWith({ id: 'm1' })
    expect(client.cursor).toBe(11)

    sockets[0]!.drop(1006)
    expect(client.status).toBe('reconnecting')
    vi.advanceTimersByTime(1000)
    expect(sockets[1]!.url).toBe('ws://test/api/v1/realtime?cursor=11')
  })

  it('asks listeners to reload when the server could not replay', () => {
    const { client, sockets } = setup()
    const resync = vi.fn()
    client.on(RESYNC, resync)
    client.start()
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: false }, 5)
    expect(resync).toHaveBeenCalledTimes(1)
    sockets[0]!.drop(1006)
    vi.advanceTimersByTime(1000)
    sockets[1]!.frame('hello', { user_id: 'u1', resumed: false }, 2000)
    expect(resync).toHaveBeenCalledTimes(2)
    expect(client.cursor).toBe(2000)
  })

  it('stops when the session ends', () => {
    const { client, sockets, signedOut } = setup()
    client.start()
    sockets[0]!.drop(4401)
    vi.advanceTimersByTime(60_000)
    expect(sockets).toHaveLength(1)
    expect(client.status).toBe('signedOut')
    expect(signedOut).toHaveBeenCalled()
  })

  it('reconnects at once when this client read too slowly', () => {
    const { client, sockets } = setup()
    client.start()
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: false }, 1)
    sockets[0]!.drop(4408)
    expect(sockets).toHaveLength(2)
  })

  it('waits 5 seconds, then more up to a minute, when the server asks for room', () => {
    const { client, sockets } = setup()
    client.start()
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: false }, 1)
    sockets[0]!.drop(4429)
    expect(client.status).toBe('reconnecting')
    vi.advanceTimersByTime(4900)
    expect(sockets).toHaveLength(1)
    vi.advanceTimersByTime(200)
    expect(sockets).toHaveLength(2)
    sockets[1]!.drop(1013, 'Reconnect')
    vi.advanceTimersByTime(9900)
    expect(sockets).toHaveLength(2)
    vi.advanceTimersByTime(200)
    expect(sockets).toHaveLength(3)
    for (let i = 0; i < 6; i++) {
      sockets.at(-1)!.drop(4429)
      vi.advanceTimersByTime(60_000)
    }
    const before = sockets.length
    sockets.at(-1)!.drop(4429)
    vi.advanceTimersByTime(60_000)
    expect(sockets).toHaveLength(before + 1)
  })

  it('backs off with growing delays and drops a silent connection', () => {
    const { client, sockets } = setup()
    client.start()
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: false, heartbeat_interval: 20 }, 1)
    // Nothing for two and a half heartbeats: the client hangs up and comes back.
    vi.advanceTimersByTime(50_000)
    expect(sockets[0]!.closedWith).toBe(4000)
    sockets[0]!.drop(4000)
    vi.advanceTimersByTime(500)
    expect(sockets).toHaveLength(2)
    sockets[1]!.drop(1006)
    vi.advanceTimersByTime(400)
    expect(sockets).toHaveLength(2)
    vi.advanceTimersByTime(700)
    expect(sockets).toHaveLength(3)
  })

  it('sends client messages only while open, and closes on stop', () => {
    const { client, sockets } = setup()
    client.start()
    expect(client.send({ type: 'typing' })).toBe(false)
    sockets[0]!.frame('hello', { user_id: 'u1', resumed: false }, 1)
    expect(client.send({ type: 'typing', conversation_id: 'c' })).toBe(true)
    expect(sockets[0]!.sent).toEqual(['{"type":"typing","conversation_id":"c"}'])
    client.stop()
    expect(sockets[0]!.closedWith).toBe(1000)
    expect(client.status).toBe('closed')
  })
})
