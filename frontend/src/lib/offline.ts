import { useSyncExternalStore } from 'react'
import { framed } from './frame'

/*
 * Reading again without a network, in the app alone: what the server answered to a page is kept
 * on the device, encrypted by the native side (Offline in mobile/), and given back when the
 * server cannot be reached. server.ts calls this around every request.
 *
 * What was kept may no longer be read: only the server knows. So each time it answers again after
 * it did not, or for the first time since the app started, the native side is told (`challenge`)
 * and shows nothing it kept before until the server gives that very thing again: when the person
 * opens it, or for the last ones by itself, slowly (`confirmRecent`). Without a network one then
 * finds what was confirmed since, and nothing that is still waiting.
 *
 * What the page has in memory follows the same rule, but for what is on screen, which stays until
 * it is left: without the server it may be opened again only if the app may keep things, the server gave it in this round, and the days are not over
 * (`mayShow`). The rest is forgotten (`onForget`) when a round begins, when the server goes away,
 * when keeping is turned off and when the days end.
 */

/** What the web side may ask of the native one: OfflinePlugin in mobile/. */
interface OfflinePlugin {
  /** Off, everything that was kept is erased. On, it is kept from now on. */
  allow: (options: { on: boolean }) => Promise<void>
  save: (options: { address: string; body: string }) => Promise<void>
  /** Fails with `nothing`, `expired` or `locked`. */
  read: (options: { address: string }) => Promise<{ body: string; at: number }>
  forget: (options: { address: string }) => Promise<void>
  challenge: () => Promise<void>
  /** Fails with `expired` once the days without the server are over. */
  left: () => Promise<void>
  /** The next one to confirm: none when there is no more, or the network is paid by use. */
  unconfirmed: () => Promise<{ address?: string }>
}

/** `offline`: the device has no network. `server`: it has, and the server does not answer. */
export type Away = 'offline' | 'server'

interface Shared {
  away: Away | null
  /** Nothing is changed here meanwhile: from then on, or once the field being written is left. */
  readOnly: boolean
  /** When it began. */
  since: number
  /** What was kept, and what the page still has of it, is too old to be shown. */
  expired: boolean
  /** Whether the native side began the last round it was told of: if not, nothing is given back. */
  sure: boolean
  /** Which round it is: what was read before it is not kept as if it were of it. */
  turn: number
  /** Whether the server answered since it was last away, or since the app started. */
  met: boolean
  /** Whether the server lets the app keep anything, once it said so. */
  allowed: Promise<boolean>
  /** The same as it was last known, also from what was kept. */
  may: boolean
  setAllowed: (on: boolean) => void
  /** When what was given back had been kept, by its address. */
  served: Map<string, number>
  listeners: Set<() => void>
  backs: Set<() => void>
  forgets: Set<() => void>
  /** One thing after the other: nothing is kept before the challenge that precedes it. */
  work: Promise<unknown>
}

interface OfflineWindow {
  synaOffline?: Shared
  Capacitor?: { Plugins: { Offline?: OfflinePlugin } }
}

// Both halves of the window are one app, and the bridge is of the first.
const host = (framed ? window.parent : window) as unknown as OfflineWindow

function begin(): Shared {
  let setAllowed: Shared['setAllowed'] = () => {}
  const allowed = new Promise<boolean>((resolve) => (setAllowed = resolve))
  return {
    away: null,
    readOnly: false,
    since: 0,
    expired: false,
    sure: true,
    turn: 0,
    met: false,
    allowed,
    may: false,
    setAllowed,
    served: new Map(),
    listeners: new Set(),
    backs: new Set(),
    forgets: new Set(),
    work: Promise.resolve(),
  }
}
const shared = (host.synaOffline ??= begin())
const plugin = (): OfflinePlugin | undefined => host.Capacitor?.Plugins.Offline

const ID = '[0-9a-f-]{36}'
/**
 * What is kept: what one reads, page by page. Nothing that manages the server or a workspace, no
 * token, key, invitation, export, audit entry or connection: a new address is left out until it
 * is written here.
 */
const READ = [
  'instance',
  'auth/me',
  'workspaces',
  `workspaces/${ID}`,
  `workspaces/${ID}/(projects|sidebar|favourites|levels|members|mention-groups|emoji)`,
  `workspaces/${ID}/(conversations|channels|threads|databases)`,
  'me/(home|sidebar|sidebar/contents|tasks|tasks/counts|tasks/feed)',
  // Home needs them: one's own captures, and what one chose for the briefing.
  'capture/inbox',
  'notifications/settings',
  `projects/${ID}`,
  `projects/${ID}/(home|pages|private-pages)`,
  `pages/${ID}`,
  `pages/${ID}/(children|content|references|living-blocks)`,
  `synced-blocks/${ID}`,
  `conversations/${ID}`,
  `conversations/${ID}/(members|messages|pins)`,
  `messages/${ID}`,
  `messages/${ID}/(thread|references)`,
  'global-messages/conversations',
  `global-messages/conversations/${ID}`,
  `global-messages/conversations/${ID}/(messages|pins)`,
  `databases/${ID}`,
  `databases/${ID}/views`,
  `database-views/${ID}`,
  `database-rows/${ID}`,
  `rows/${ID}/conversation`,
]
const GETS = new RegExp(`^/api/v1/(${READ.join('|')})$`, 'i')
// They change nothing: what is asked is too long for an address.
const POSTS = new RegExp(`^/api/v1/databases/${ID}/(query|calculations)$`, 'i')

/** The name an answer is kept by, or null when it is not kept. */
export function keptAs(method: string, path: string, body: string | null): string | null {
  const [name] = path.split('?') as [string]
  if (method === 'GET' && GETS.test(name)) return `GET ${path}`
  if (method === 'POST' && POSTS.test(name)) return `POST ${path}\n${body ?? ''}`
  return null
}

const changed = () => shared.listeners.forEach((listener) => listener())
const forget = () => shared.forgets.forEach((listener) => listener())

function next(what: () => Promise<unknown>): Promise<unknown> {
  // What fails is only not kept: whoever asked has the answer of the server.
  shared.work = shared.work.then(what).catch(() => {})
  return shared.work
}

function fieldInUse(): Element | null {
  let active = (host as unknown as Window).document.activeElement
  if (active instanceof HTMLIFrameElement) active = active.contentDocument?.activeElement ?? null
  return active?.matches('input, textarea') ? active : null
}

/** Asks the native side to begin a round. At once: what fails meanwhile must not find the old one. */
function challenge(): void {
  const native = plugin()
  if (!native) return
  const turn = (shared.turn += 1)
  shared.sure = false
  const begun = native.challenge().then(() => {
    if (turn === shared.turn) shared.sure = true
  })
  void next(() => begun)
}

/** The server could not be reached. */
export function away(why: Away): void {
  shared.met = false
  void checkAge()
  if (shared.away === why) return
  if (!shared.away) {
    shared.since = Date.now()
    const field = fieldInUse()
    shared.readOnly = !field
    // What is in it is given to whoever keeps it, before it closes.
    const close = () =>
      setTimeout(() => {
        shared.readOnly = shared.away !== null
        changed()
      })
    field?.addEventListener('blur', close, { once: true })
  }
  const first = !shared.away
  shared.away = why
  changed()
  if (first) forget()
}

/** The server answered. */
export function answered(): void {
  if (shared.met && !shared.expired) return
  shared.met = true
  challenge()
  void confirmRecent()
  if (!shared.away && !shared.expired) return forget()
  shared.away = null
  shared.readOnly = false
  shared.expired = false
  shared.served.clear()
  changed()
  forget()
  for (const back of shared.backs) back()
}

/** What this person may read changed: what was kept waits to be confirmed again. */
export function doubtKept(): void {
  if (!plugin()) return
  challenge()
  void confirmRecent()
  forget()
}

const DAYS_MS = 7 * 86_400_000

/** Closes what is on screen too once the days without the server are over. */
async function checkAge(): Promise<void> {
  if (shared.expired) return
  const native = plugin()
  if (!native) return
  const long = shared.away !== null && Date.now() - shared.since > DAYS_MS
  const over = await native.left().then(
    () => false,
    (error: unknown) => (error as { code?: unknown } | null)?.code === 'expired',
  )
  if (long || over) expire()
}

function expire(): void {
  if (shared.expired) return
  shared.expired = true
  shared.served.clear()
  changed()
  forget()
}

/** Whether what is read and written may stay on the device: never on the web. */
export const mayKeep = () => shared.may

/** The round it is now: what the server gives is of it. */
export const roundNow = () => shared.turn
/** Whether what the server gave in a round may be shown without it. */
export const mayShow = (round: number | undefined) =>
  shared.may && !shared.expired && round === shared.turn

/** Says whether the server lets the app keep what it reads. */
export function allowKept(on: boolean): void {
  const dropped = shared.may && !on
  shared.may = on
  shared.setAllowed(on)
  shared.allowed = Promise.resolve(on)
  void next(async () => {
    // A round that could not begin before begins now, or what was kept stays closed.
    const { turn } = shared
    if (on && !shared.sure) {
      await plugin()?.challenge()
      shared.sure = turn === shared.turn
    }
    await plugin()?.allow({ on })
  })
  if (on) return void confirmRecent()
  if (!dropped) return
  shared.served.clear()
  forget()
}

/** Keeps an answer, once it is known whether it may be. */
export function keep(address: string, response: Response): void {
  if (!plugin()) return
  const { turn } = shared
  const copy = response.clone()
  void shared.allowed.then((on) => {
    if (on)
      void next(async () => {
        const body = await copy.text()
        if (turn === shared.turn)
          await plugin()!.save({ address, body: withoutAdmin(address, body) })
      })
  })
}

const INSTANCE = 'GET /api/v1/instance'
const MEMBERS = new RegExp(`^GET /api/v1/workspaces/${ID}/members$`, 'i')
/** Without how the server is connected, and what manages people: of no use offline. */
function withoutAdmin(address: string, body: string): string {
  if (address === INSTANCE) {
    const instance = JSON.parse(body) as Record<string, unknown>
    const none = { mcp_url: null, services: null, push_public_key: null, push_relay_url: null }
    return JSON.stringify({ ...instance, auth_providers: [], ...none })
  }
  if (!MEMBERS.test(address)) return body
  const none = { email: '', clearance_rank: 0, all_projects: true, joined_at: null }
  return JSON.stringify((JSON.parse(body) as object[]).map((one) => ({ ...one, ...none })))
}

/** The server no longer gives it. */
export function forgetKept(address: string): void {
  void next(() => plugin()?.forget({ address }) ?? Promise.resolve())
}

/** What was kept, as if the server had answered: nothing until the round it is of has begun. */
export async function readKept(address: string): Promise<Response | null> {
  try {
    let work: Promise<unknown> | undefined
    while (work !== shared.work) await (work = shared.work)
    const { turn } = shared
    if (!shared.sure || shared.expired) return null
    const { body, at } = await plugin()!.read({ address })
    if (turn !== shared.turn) return null
    // Kept only where it may be.
    if (address === INSTANCE) shared.may = true
    shared.served.set(address, at)
    changed()
    return new Response(body, { headers: { 'Content-Type': 'application/json' } })
  } catch (error) {
    if ((error as { code?: unknown } | null)?.code === 'expired') expire()
    return null
  }
}

// How many are confirmed by themselves, and the pause between one and the next.
const RECENT = 50
const PAUSE_MS = 3000
let confirming = false

/** Asks the server again for the last things that were opened, one at a time. */
async function confirmRecent(): Promise<void> {
  if (framed || confirming || !plugin()) return
  confirming = true
  try {
    let last: string | undefined
    for (let asked = 0; asked < RECENT; asked += 1) {
      await new Promise((resolve) => setTimeout(resolve, PAUSE_MS))
      await shared.work
      if (shared.away || document.visibilityState !== 'visible') return
      const { address } = await plugin()!.unconfirmed()
      // One that stays is neither given nor refused, as when the server is busy: another time.
      if (!address || address === last) return
      last = address
      await ask(address)
    }
  } catch {
    // The next time the server is back.
  } finally {
    confirming = false
  }
}

function ask(address: string): Promise<unknown> {
  const [method, path = '', body] = /^(\w+) ([^\n]*)(?:\n(.*))?$/s.exec(address)?.slice(1) ?? []
  if (method !== 'IMAGE') {
    const json = { method, body, headers: { 'Content-Type': 'application/json' } }
    return window.fetch(path, method === 'POST' ? json : undefined)
  }
  // The native side answers images, and keeps them.
  return new Promise((resolve) => {
    const image = new Image()
    image.onload = image.onerror = resolve
    image.src = path
  })
}

if (plugin()) {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return
    void checkAge()
    if (shared.met) void confirmRecent()
  })
  setInterval(() => shared.away && void checkAge(), 60_000)
  // Before a request finds out: what is being written is put away at once.
  window.addEventListener('offline', () => away('offline'))
}

// --- For the page

function subscribe(listener: () => void) {
  shared.listeners.add(listener)
  return () => shared.listeners.delete(listener)
}

/** Why the server cannot be reached, in the app; always null on the web. */
export const useAway = (): Away | null => useSyncExternalStore(subscribe, () => shared.away)
/** Whether databases cannot be changed for now, in the app without its server. */
export const useReadOnly = (): boolean => useSyncExternalStore(subscribe, () => shared.readOnly)
export const isAway = () => shared.away !== null
export const isExpired = () => shared.expired
export const useExpired = (): boolean => useSyncExternalStore(subscribe, () => shared.expired)

/** Calls `then` when the server is back. */
export function onBack(then: () => void): () => void {
  shared.backs.add(then)
  return () => shared.backs.delete(then)
}

/** Calls `then` when what is in memory is to go, but for what `mayShow` allows without a server. */
export function onForget(then: () => void): () => void {
  shared.forgets.add(then)
  return () => shared.forgets.delete(then)
}

/**
 * How old what is on screen is: the oldest answer given back about the thing the address leads to,
 * or else when the server went away, for what had been read before.
 */
export function useSavedAt(pathname: string): number {
  return useSyncExternalStore(subscribe, () => {
    const id = pathname.match(new RegExp(ID, 'gi'))?.at(-1)
    const about = [...shared.served].filter(([address]) =>
      address.includes(id ?? '/api/v1/me/home'),
    )
    return Math.min(shared.since, ...about.map(([, at]) => at))
  })
}
