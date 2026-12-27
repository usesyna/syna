/*
 * Where the server is. On the web it is the address of the page, with the session in a cookie,
 * and nothing here does anything. In the native app the page comes from the app itself: this
 * sends what asks for `/api` to the server in use, with the token of this device and without
 * cookies. Images, videos and links to files keep their address: the native side answers them.
 *
 * It must run before anything asks the server: main.tsx imports it first.
 */
import { framed } from './frame'
import { allowKept, answered, away, forgetKept, keep, keptAs, readKept } from './offline'

export interface AppServer {
  id: string
  url: string
  /** The email of who is signed in there. */
  person: string
}

/** What the web side may ask of the native one: ServersPlugin in mobile/. */
interface ServersPlugin {
  list: () => Promise<{ servers: AppServer[]; active: string | null }>
  /** `contract`: `app_contract` of `/instance`, or `missing` on a server older than the app. */
  look: (options: { url: string }) => Promise<{ url: string; contract: number | null | 'missing' }>
  signIn: (options: { url: string }) => Promise<void>
  activate: (options: { id?: string }) => Promise<void>
  remove: (options: { id: string }) => Promise<void>
  token: (options: { refused?: string }) => Promise<{ token: string }>
  /** Adds to a file the page is handing over, or starts one: `data` is in base64. */
  write: (options: { file?: string; data: string }) => Promise<{ file: string }>
  /** Deletes one that was handed over, if it is still there. */
  discard: (options: { file: string }) => Promise<void>
  open: (options: { name: string; file: string }) => Promise<void>
  /** `fileFailed`: a file of the server the person tapped could not be opened. */
  addListener: (event: 'fileFailed', then: () => void) => { remove: () => void }
}

/** Something shared to Syna from another app, still on the phone. */
export interface WaitingItem {
  id: string
  /** When it was shared: a date on iOS, milliseconds on Android. */
  at: string | number
  url?: string
  title?: string
  text?: string
  note?: string
  /** What only the page understands, in JSON: features/app/waiting.ts. */
  more?: string
  files: { name: string; type: string; size: number }[]
}

export type KeptItem = Pick<WaitingItem, 'id' | 'url' | 'title' | 'text' | 'note' | 'more'> & {
  files?: { file: string; name: string; type: string }[]
  /** When it was written, in milliseconds, if not now: its 30 days count from there. */
  at?: number
}

interface AppLock {
  /** Seconds after leaving the app; null when it never locks. */
  after: number | null
  /** What the phone knows its person by; `none` when it has no code either. */
  kind: 'face' | 'touch' | 'optic' | 'biometric' | 'code' | 'none'
  choices: number[]
}

/** What the phone does for the server in use: PhonePlugin in mobile/. */
/** What a widget of the phone begins. */
export type CaptureStart = 'note' | 'photo' | 'voice'

interface PhonePlugin {
  waiting: (options: { maxBytes?: number }) => Promise<{ items: WaitingItem[] }>
  read: (options: { id: string; file: number; piece: number }) => Promise<{ data: string }>
  forget: (options: { id: string }) => Promise<void>
  /** What was written here and is not sent yet. `file`: what `Servers.write` answered. */
  keep: (item: KeptItem) => Promise<void>
  lock: () => Promise<AppLock>
  /** Asks the person first. Without `after` it never locks. */
  setLock: (options: { after?: number }) => Promise<AppLock>
  /** The link that opened the app: a page of this server, or a server the app does not have. */
  link: () => Promise<{ path?: string; unknown?: string; start?: CaptureStart }>
  forgetLink: () => Promise<void>
  /**
   * Opens the camera of the capture, whose input is `id`. Only once after a widget asked for it: a
   * page may open it for a finger alone.
   */
  press: (input: { id: string }) => Promise<void>
  addListener: (event: 'link', then: () => void) => { remove: () => void }
}

// How the server closes the socket of who is not signed in.
const SIGNED_OUT = 4401

/** The contracts with a server this app speaks: `app_contract` of `/instance`. */
export const CONTRACTS = { oldest: 1, newest: 1 }

/** The notifications of this device from the server in use: PushPlugin in mobile/. */
interface PushPlugin {
  /**
   * `on`: this device has an address for the server, which calls it `id` once it knows it.
   * `relay`: the only relay this app uses.
   */
  state: () => Promise<{
    supported: boolean
    permission: 'prompt' | 'granted' | 'denied'
    on: boolean
    id: string | null
    relay: string
  }>
  /**
   * Asks the person the first time, and registers the device with the server. Fails with
   * `blocked` when they said no, and with `unsupported` for another relay.
   */
  turnOn: (options: { relay: string; key: string }) => Promise<void>
  turnOff: () => Promise<void>
  /** What is unread on this server, for the number on the icon. */
  unread: (options: { count: number }) => Promise<void>
  openSettings: () => Promise<void>
  /** `open`: the person tapped a notification of this server, which leads to `path`. */
  addListener: (event: 'open', then: (event: { path: string }) => void) => { remove: () => void }
}

interface AppWindow {
  /** Set by the native side before the page runs. */
  synaApp?: { server: AppServer | null }
  Capacitor?: { Plugins: { Servers: ServersPlugin; Phone: PhonePlugin; Push?: PushPlugin } }
}

// The half beside has no bridge of its own: it uses the one of the page it is in.
const host = (framed ? window.parent : window) as unknown as AppWindow

/** Whether this is the native app. */
export const inApp = Boolean(host.synaApp)
/** The server in use: none on the web, and in the app until one is chosen. */
export const appServer: AppServer | null = host.synaApp?.server ?? null
/** The address people know the server by: of links to copy, and of links that lead here. */
export const serverOrigin = appServer?.url ?? window.location.origin

/** The address of the open page, as other people can open it. */
export function pageAddress(): URL {
  const { pathname, search, hash } = window.location
  return new URL(`${pathname}${search}${hash}`, serverOrigin)
}

export const servers = (): ServersPlugin => host.Capacitor!.Plugins.Servers
export const phone = (): PhonePlugin => host.Capacitor!.Plugins.Phone

/** An app without notifications: built without them, or older than this page. */
const noPush: PushPlugin = {
  state: () =>
    Promise.resolve({ supported: false, permission: 'denied', on: false, id: null, relay: '' }),
  turnOn: () => Promise.reject(Object.assign(new Error('No notifications'), { code: 'failed' })),
  turnOff: () => Promise.resolve(),
  unread: () => Promise.resolve(),
  openSettings: () => Promise.resolve(),
  addListener: () => ({ remove: () => {} }),
}
export const nativePush = (): PushPlugin => host.Capacitor?.Plugins.Push ?? noPush

/** The code a call to the native side failed with, such as `unreachable`. */
export function appErrorCode(error: unknown): string | null {
  const code = error && typeof error === 'object' && 'code' in error ? error.code : null
  return typeof code === 'string' ? code : null
}

/** Opens a page of the server in the browser of the system, for what the app cannot do. */
export function openInBrowser(path: string): void {
  window.open(`${serverOrigin}${path}`, '_blank', 'noopener')
}

/** The path on the server of an address of this page, or null when it is not of the API. */
function apiPath(address: string | URL): string | null {
  const url = new URL(address, window.location.href)
  return url.host === window.location.host && url.pathname.startsWith('/api/')
    ? `${url.pathname}${url.search}`
    : null
}

let expired = false
/** Whether the device is signed out only because it was signed in for as long as it may be. */
export const signInExpired = () => expired

let lastToken: string | undefined
/** The token of this device. None once it is signed out: the server then says so itself. */
async function accessToken(refused?: string): Promise<string | null> {
  try {
    const { token } = await servers().token(refused ? { refused } : {})
    expired = false
    lastToken = token
    return token
  } catch (error) {
    const code = appErrorCode(error)
    expired = code === 'app.sign_in_expired'
    if (expired || code === 'signed_out') return null
    throw error
  }
}

/**
 * The page was told that the session ended, as through the socket: what was kept goes, and the
 * native side, which still has a token, hears it from the server too.
 */
export function signedOut(): void {
  allowKept(false)
  // Not reached, it would still take the session for good.
  const tell = () => void accessToken(lastToken).catch(() => setTimeout(tell, 10_000))
  tell()
}

/** The code of an answer of the API; null for any other. */
async function codeOf(response: Response): Promise<string | null> {
  const answer = (await response
    .clone()
    .json()
    .catch(() => null)) as { code?: unknown } | null
  return typeof answer?.code === 'string' ? answer.code : null
}

function install(server: AppServer | null) {
  const { fetch: webFetch, WebSocket: WebSocketOfPage, XMLHttpRequest: Xhr } = window
  const origin = server?.url ?? 'https://no-server.invalid'

  let looking: Promise<boolean> | null = null
  /**
   * Whether a request that failed did because the server is not there. A page cannot tell that
   * from an answer it may not read, as an error before the server is itself: the native side can.
   */
  async function unreachable(error: unknown): Promise<boolean> {
    const code = appErrorCode(error)
    if (code) return code === 'unreachable' || code === 'restarting'
    if (!(error instanceof TypeError)) return false
    looking ??= servers()
      .look({ url: origin })
      .then(
        () => false,
        (failed: unknown) => ['unreachable', 'restarting'].includes(appErrorCode(failed) ?? ''),
      )
      .finally(() => (looking = null))
    return looking
  }

  /** What was kept, in place of an answer that did not come. */
  async function instead(address: string | null, error: unknown): Promise<Response | null> {
    const starting = error instanceof Response || appErrorCode(error) === 'restarting'
    away(starting || navigator.onLine ? 'server' : 'offline')
    return address ? readKept(address) : null
  }

  /** Notes what an answer says, beyond what it is for. */
  async function heard(response: Response, path: string, address: string | null) {
    answered()
    if (response.ok && address) keep(address, response)
    if (response.ok && path === '/api/v1/instance') {
      const instance = (await response
        .clone()
        .json()
        .catch(() => null)) as { app_offline?: boolean } | null
      allowKept(instance?.app_offline === true)
    }
    if (address && [403, 404, 410].includes(response.status)) forgetKept(address)
    if (response.status === 403 && (await codeOf(response)) === 'app.disabled') allowKept(false)
  }

  async function send(
    request: Request,
    path: string,
    body: ArrayBuffer | null,
    token: string | null,
  ) {
    const headers = new Headers(request.headers)
    if (token) headers.set('Authorization', `Bearer ${token}`)
    return webFetch(`${origin}${path}`, {
      method: request.method,
      headers,
      body,
      signal: request.signal,
      credentials: 'omit',
      cache: request.cache,
    })
  }

  window.fetch = async (input, init) => {
    const path = apiPath(input instanceof Request ? input.url : input)
    if (path === null) return webFetch(input, init)
    const request = new Request(
      input instanceof Request ? input : new URL(input, window.location.href),
      init,
    )
    const reads = request.method === 'GET' || request.method === 'HEAD'
    const body = reads ? null : await request.arrayBuffer()
    if (!server || request.credentials === 'omit') return send(request, path, body, null)
    // Only a small question in JSON has a name of its own: a file that leaves is not read here.
    const asked = body && request.headers.get('Content-Type')?.includes('json')
    const address = keptAs(request.method, path, asked ? new TextDecoder().decode(body) : null)
    try {
      const token = await accessToken()
      let response = await send(request, path, body, token)
      // Only when the token is what was refused: a wrong password is an answer, sent once.
      if (response.status === 401 && token && (await codeOf(response)) === 'auth.invalid_token') {
        const next = await accessToken(token)
        if (next) response = await send(request, path, body, next)
      }
      // A proxy says so while the server starts. With a code it is the server that answers.
      if (response.status >= 502 && response.status <= 504 && !(await codeOf(response)))
        return (await instead(address, response)) ?? response
      await heard(response, path, address)
      return response
    } catch (error) {
      const code = appErrorCode(error)
      // An answer of the server to the app, such as `app.disabled`: whoever asked reads it.
      if (code?.startsWith('app.')) {
        if (code === 'app.disabled') allowKept(false)
        return Response.json({ code }, { status: 403 })
      }
      if (!request.signal.aborted && (await unreachable(error))) {
        const kept = await instead(address, error)
        if (kept) return kept
      }
      throw code ? new TypeError('The server cannot be reached', { cause: error }) : error
    }
  }

  // Uploads, which report how much has gone out.
  window.XMLHttpRequest = class extends Xhr {
    private toServer = false
    private sent = false
    private stopped = false
    private address: [method: string, url: string] = ['', '']
    private headers: [name: string, value: string][] = []
    private body: XMLHttpRequestBodyInit | null = null
    private token: string | null = null
    private again: 'may' | 'does' | 'did' = 'may'

    constructor() {
      super()
      // Before those of the page, which must not hear of an answer that is asked for again.
      const hold = (event: Event) => {
        if (this.again === 'does') event.stopImmediatePropagation()
      }
      this.addEventListener('readystatechange', (event) => {
        if (this.readyState === 4 && this.again === 'may' && this.refused()) this.again = 'does'
        hold(event)
      })
      this.addEventListener('load', hold)
      this.addEventListener('loadend', (event) => {
        if (this.again !== 'does') return
        hold(event)
        this.again = 'did'
        this.sent = false
        this.sendWith(this.token ?? undefined)
      })
    }
    override open(method: string, url: string | URL, ...rest: []) {
      const path = apiPath(url)
      this.toServer = path !== null
      this.address = [method, path === null ? String(url) : `${origin}${path}`]
      this.headers = []
      this.again = 'may'
      this.stopped = this.sent = false
      super.open(...this.address, ...rest)
    }
    override setRequestHeader(name: string, value: string) {
      super.setRequestHeader(name, value)
      this.headers.push([name, value])
    }
    override send(body?: XMLHttpRequestBodyInit | null) {
      if (!this.toServer) return super.send(body)
      this.withCredentials = false
      this.body = body ?? null
      this.sendWith()
    }
    private sendWith(refused?: string) {
      accessToken(refused).then(
        (token) => {
          if (this.stopped) return
          this.sent = true
          if (refused && !token) {
            // Signed out: the answer there was is the last one.
            for (const type of ['readystatechange', 'load', 'loadend'])
              this.dispatchEvent(new ProgressEvent(type))
            return
          }
          if (refused) {
            super.open(...this.address)
            for (const header of this.headers) super.setRequestHeader(...header)
          }
          this.token = token
          if (token) super.setRequestHeader('Authorization', `Bearer ${token}`)
          super.send(this.body)
        },
        () => {
          if (this.stopped) return
          this.dispatchEvent(new ProgressEvent('error'))
          this.dispatchEvent(new ProgressEvent('loadend'))
        },
      )
    }
    /** Whether the server refused the token itself, which another one may replace. */
    private refused(): boolean {
      if (!this.toServer || !this.token || this.status !== 401) return false
      try {
        const answer = (
          this.responseType === 'json' ? this.response : JSON.parse(this.responseText)
        ) as { code?: unknown } | null
        return answer?.code === 'auth.invalid_token'
      } catch {
        return false
      }
    }
    override abort() {
      this.stopped = true
      super.abort()
      if (!this.toServer || this.sent) return
      this.dispatchEvent(new ProgressEvent('abort'))
      this.dispatchEvent(new ProgressEvent('loadend'))
    }
  }

  // A socket cannot carry the token: it opens with a ticket good for one time.
  async function ticketFor(pathname: string): Promise<string[] | null> {
    const response = await window.fetch('/api/v1/auth/app/socket-tickets', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: pathname.replace('/api/v1', '') }),
    })
    if (response.status === 401) return null
    if (!response.ok) throw new Error(`No ticket: ${response.status}`)
    const { ticket } = (await response.json()) as { ticket: string }
    return ['syna', `syna.ticket.${ticket}`]
  }

  class ServerSocket extends EventTarget {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSING = 2
    static readonly CLOSED = 3
    readonly CONNECTING = 0
    readonly OPEN = 1
    readonly CLOSING = 2
    readonly CLOSED = 3
    binaryType: BinaryType = 'blob'
    onopen: ((event: Event) => void) | null = null
    onmessage: ((event: MessageEvent) => void) | null = null
    onclose: ((event: CloseEvent) => void) | null = null
    onerror: ((event: Event) => void) | null = null
    readonly url: string
    private socket: WebSocket | null = null
    private ended = false

    constructor(address: string | URL) {
      super()
      const url = new URL(address, window.location.href)
      this.url = `${origin.replace(/^http/, 'ws')}${url.pathname}${url.search}`
      // After whoever extends this class: what it stops does not reach these.
      queueMicrotask(() => {
        this.addEventListener('open', (event) => this.onopen?.(event))
        this.addEventListener('message', (event) => this.onmessage?.(event as MessageEvent))
        this.addEventListener('close', (event) => this.onclose?.(event as CloseEvent))
        this.addEventListener('error', (event) => this.onerror?.(event))
      })
      ticketFor(url.pathname).then(
        (protocols) =>
          protocols
            ? this.connect(protocols)
            : this.end(new CloseEvent('close', { code: SIGNED_OUT })),
        () => this.end(new CloseEvent('close', { code: 1006 })),
      )
    }

    get readyState() {
      if (this.ended) return ServerSocket.CLOSED
      return this.socket?.readyState ?? ServerSocket.CONNECTING
    }
    get bufferedAmount() {
      return this.socket?.bufferedAmount ?? 0
    }
    send(data: string | ArrayBufferLike | Blob | ArrayBufferView<ArrayBuffer>) {
      if (!this.socket) throw new DOMException('Still connecting', 'InvalidStateError')
      this.socket.send(data)
    }
    close(code?: number, reason?: string) {
      if (this.socket) this.socket.close(code, reason)
      else queueMicrotask(() => this.end(new CloseEvent('close', { code: code ?? 1005 })))
    }

    private connect(protocols: string[]) {
      if (this.ended) return
      const socket = new WebSocketOfPage(this.url, protocols)
      this.socket = socket
      socket.binaryType = this.binaryType
      socket.onopen = () => this.dispatchEvent(new Event('open'))
      socket.onerror = () => this.dispatchEvent(new Event('error'))
      socket.onmessage = ({ data }: MessageEvent<unknown>) =>
        this.dispatchEvent(new MessageEvent('message', { data }))
      socket.onclose = ({ code, reason, wasClean }) =>
        this.end(new CloseEvent('close', { code, reason, wasClean }))
    }
    private end(event: CloseEvent) {
      if (this.ended) return
      this.ended = true
      this.dispatchEvent(event)
    }
  }

  // The app opens no socket but those of its server.
  window.WebSocket = ServerSocket as unknown as typeof WebSocket

  // A file made on the page has no address the native side can open: it is handed over.
  const click = HTMLAnchorElement.prototype.click
  HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
    if (this.download && this.href.startsWith('blob:')) void openBlob(this.href, this.download)
    else click.call(this)
  }
}

// How much of a file crosses to the native side at once, in bytes.
const PIECE = 1 << 20

function base64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const data = String(reader.result)
      resolve(data.slice(data.indexOf(',') + 1))
    }
    reader.onerror = () => reject(reader.error ?? new Error('Not read'))
    reader.readAsDataURL(blob)
  })
}

async function openBlob(url: string, name: string) {
  const file = await handOver(await (await fetch(url)).blob())
  await servers().open({ name, file })
}

/** Gives a file to the native side, which knows it by the name it answers. */
export async function handOver(blob: Blob): Promise<string> {
  let file: string | undefined
  let start = 0
  try {
    do {
      const data = blob.size ? await base64(blob.slice(start, start + PIECE)) : ''
      file = (await servers().write({ file, data })).file
      start += PIECE
    } while (start < blob.size)
    return file
  } catch (error) {
    // Half of it is of no use, and is not encrypted.
    if (file) await discard([file])
    throw error
  }
}

/** Deletes files that were handed over and nobody took. */
export async function discard(files: string[]): Promise<void> {
  for (const file of files)
    await servers()
      .discard({ file })
      .catch(() => {})
}

if (inApp) install(appServer)
