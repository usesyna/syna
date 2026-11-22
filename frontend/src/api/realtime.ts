/*
 * The realtime event stream: one WebSocket per signed-in person, shared by the
 * whole app (backend: syna.realtime).
 *
 * Every frame is `{ type, seq, at, workspace_id, data }`. Durable events carry
 * a `seq`, delivered in order; the last one seen is the cursor, an opaque value
 * (never compared or computed with) sent back as `?cursor=` when the
 * stream reconnects so that the server replays what was missed. When it cannot
 * (the gap is too old or too long), `hello` says `resumed: false` and the
 * client emits `RESYNC`: whoever keeps state from events loads it again.
 *
 * The socket authenticates with the session cookie. Close codes:
 *   4401  the session ended: stop, the person signs in again
 *   4408  this client read too slowly: reconnect at once with the cursor
 *   4429  too many connections, 1013 the server is busy: wait, 5 seconds at
 *         first and up to a minute, then reconnect with the cursor
 * anything else reconnects with a growing, jittered delay.
 *
 * Use it through RealtimeProvider and the hooks there; this module has no React.
 */

export interface RealtimeFrame<T = unknown> {
  type: string
  /** Opaque: only ever stored and sent back. */
  seq: string | number | null
  /** For durable events, the publication watermark in stream order. */
  at: string | null
  workspace_id: string | null
  data: T
}

/** Emitted when the server could not replay: reload what events keep fresh. */
export const RESYNC = 'realtime.resync'

/**
 * - `connecting`: the first connection is being opened.
 * - `open`: events flow.
 * - `reconnecting`: the stream dropped and is coming back.
 * - `signedOut`: the session ended, nothing more will arrive.
 * - `closed`: stopped on purpose (sign-out, unmount).
 */
export type RealtimeStatus = 'connecting' | 'open' | 'reconnecting' | 'signedOut' | 'closed'

type Listener = (frame: RealtimeFrame) => void

interface ClientOptions {
  url?: () => string
  /** The session ended (close code 4401). */
  onSignedOut?: () => void
  /** For tests. */
  createSocket?: (url: string) => WebSocket
}

const CLOSE_UNAUTHENTICATED = 4401
const CLOSE_SLOW_CONSUMER = 4408
const CLOSE_TOO_MANY = 4429
const CLOSE_TRY_AGAIN = 1013
const FIRST_DELAY_MS = 500
const MAX_DELAY_MS = 30_000
// When the server asks for patience, the wait starts longer and grows further.
const THROTTLED_FIRST_DELAY_MS = 5_000
const THROTTLED_MAX_DELAY_MS = 60_000
// Without a heartbeat for this many intervals, the connection is presumed dead.
const MISSED_HEARTBEATS = 2.5
const DEFAULT_HEARTBEAT_S = 20

function defaultUrl(): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}/api/v1/realtime`
}

export class RealtimeClient {
  status: RealtimeStatus = 'closed'
  /** The last `seq` received, as given: where a reconnection resumes from. */
  cursor: string | number | null = null
  userId: string | null = null

  private socket: WebSocket | null = null
  private listeners = new Map<string, Set<Listener>>()
  private statusListeners = new Set<(status: RealtimeStatus) => void>()
  private attempt = 0
  private throttled = 0
  private retryTimer: ReturnType<typeof setTimeout> | null = null
  private watchdog: ReturnType<typeof setTimeout> | null = null
  private heartbeatMs = DEFAULT_HEARTBEAT_S * 1000
  private stopped = true
  private hadHello = false
  private readonly options: ClientOptions

  constructor(options: ClientOptions = {}) {
    this.options = options
  }

  /** Opens the stream and keeps it open until `stop()`. */
  start(cursor: string | null = null): void {
    if (!this.stopped) return
    this.stopped = false
    this.cursor = cursor
    window.addEventListener('online', this.reconnectNow)
    this.setStatus('connecting')
    this.open()
  }

  /** Closes the stream for good, for example on sign-out. */
  stop(): void {
    this.stopped = true
    window.removeEventListener('online', this.reconnectNow)
    this.clearTimers()
    const socket = this.socket
    this.socket = null
    if (socket) {
      socket.onclose = null
      socket.close(1000)
    }
    this.cursor = null
    this.hadHello = false
    this.setStatus('closed')
  }

  /** Calls `listener` for every frame of this type; `*` receives them all. Returns the unsubscribe. */
  on(type: string, listener: Listener): () => void {
    let set = this.listeners.get(type)
    if (!set) {
      set = new Set()
      this.listeners.set(type, set)
    }
    set.add(listener)
    return () => set.delete(listener)
  }

  onStatus(listener: (status: RealtimeStatus) => void): () => void {
    this.statusListeners.add(listener)
    return () => this.statusListeners.delete(listener)
  }

  /** Sends a client message, such as typing. Dropped while the stream is down: they are ephemeral. */
  send(message: { type: string } & Record<string, unknown>): boolean {
    if (this.socket?.readyState !== WebSocket.OPEN || this.status !== 'open') return false
    this.socket.send(JSON.stringify(message))
    return true
  }

  private readonly reconnectNow = () => {
    if (this.stopped || this.status === 'open' || this.status === 'signedOut') return
    this.clearTimers()
    this.attempt = 0
    this.throttled = 0
    this.open()
  }

  private open(): void {
    const base = (this.options.url ?? defaultUrl)()
    const url =
      this.cursor === null ? base : `${base}?cursor=${encodeURIComponent(String(this.cursor))}`
    let socket: WebSocket
    try {
      socket = this.options.createSocket ? this.options.createSocket(url) : new WebSocket(url)
    } catch {
      this.scheduleRetry()
      return
    }
    this.socket = socket
    socket.onmessage = (event) => this.receive(event.data)
    socket.onclose = (event) => {
      if (this.socket !== socket) return
      this.socket = null
      this.clearTimers()
      this.closed(event.code)
    }
    socket.onerror = () => {
      // A close event follows: the retry is decided there.
    }
    this.armWatchdog()
  }

  private closed(code: number): void {
    if (this.stopped) return
    if (code === CLOSE_UNAUTHENTICATED) {
      this.stopped = true
      this.setStatus('signedOut')
      this.options.onSignedOut?.()
      return
    }
    if (code === CLOSE_TOO_MANY || code === CLOSE_TRY_AGAIN) {
      // The quiet "reconnecting" state, and no hurry: the server asked for room.
      this.setStatus('reconnecting')
      this.scheduleRetry(true)
      return
    }
    this.setStatus(this.hadHello ? 'reconnecting' : 'connecting')
    if (code === CLOSE_SLOW_CONSUMER) {
      this.attempt = 0
      this.open()
    } else {
      this.scheduleRetry()
    }
  }

  private scheduleRetry(throttled = false): void {
    if (this.stopped) return
    let base: number
    if (throttled) {
      base = Math.min(THROTTLED_MAX_DELAY_MS, THROTTLED_FIRST_DELAY_MS * 2 ** this.throttled)
      this.throttled += 1
    } else {
      base = Math.min(MAX_DELAY_MS, FIRST_DELAY_MS * 2 ** this.attempt)
      this.attempt += 1
    }
    // Jitter, so that a restarted server is not hit by every client at once.
    const delay = throttled ? base : base / 2 + Math.random() * (base / 2)
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null
      this.open()
    }, delay)
  }

  private receive(raw: unknown): void {
    if (typeof raw !== 'string') return
    let frame: RealtimeFrame
    try {
      frame = JSON.parse(raw) as RealtimeFrame
    } catch {
      return
    }
    if (!frame || typeof frame.type !== 'string') return
    this.armWatchdog()
    if (frame.type === 'hello') {
      const data = frame.data as { user_id: string; resumed: boolean; heartbeat_interval?: number }
      this.hadHello = true
      this.userId = data.user_id
      this.attempt = 0
      this.throttled = 0
      if (data.heartbeat_interval) this.heartbeatMs = data.heartbeat_interval * 1000
      this.cursor = frame.seq ?? this.cursor
      this.setStatus('open')
      this.emit(frame)
      if (!data.resumed) {
        this.emit({ type: RESYNC, seq: null, at: null, workspace_id: null, data: null })
      }
      return
    }
    // Durable events and heartbeats arrive in order: the latest one is where to resume.
    if (frame.seq !== null && frame.seq !== undefined) this.cursor = frame.seq
    if (frame.type === 'heartbeat' || frame.type === 'pong') return
    this.emit(frame)
  }

  private emit(frame: RealtimeFrame): void {
    for (const key of [frame.type, '*']) {
      for (const listener of this.listeners.get(key) ?? []) {
        try {
          listener(frame)
        } catch (error) {
          // One broken listener must not stop the others.
          console.error(error)
        }
      }
    }
  }

  private armWatchdog(): void {
    if (this.watchdog) clearTimeout(this.watchdog)
    this.watchdog = setTimeout(() => {
      // Silent for too long: drop it and come back with the cursor.
      this.socket?.close(4000, 'No heartbeat')
    }, this.heartbeatMs * MISSED_HEARTBEATS)
  }

  private clearTimers(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer)
    if (this.watchdog) clearTimeout(this.watchdog)
    this.retryTimer = null
    this.watchdog = null
  }

  private setStatus(status: RealtimeStatus): void {
    if (this.status === status) return
    this.status = status
    for (const listener of this.statusListeners) listener(status)
  }
}
