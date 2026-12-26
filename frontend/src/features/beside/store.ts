import { useSyncExternalStore } from 'react'
import { BESIDE_FRAME, canFrame, framed } from '@/lib/frame'
import { useMediaQuery } from '@/lib/useMediaQuery'

/** Two halves and the sidebar need this much room; below it only one half shows. */
export const WIDE = '(min-width: 1100px)'
/** No half gets narrower than this, in pixels. */
export const MIN_HALF = 380

const PLACE = 'syna.beside'
const SHARE = 'syna.besideShare'

export interface Beside {
  /** Who opened it: another person signing in on the same tab starts with one half. */
  userId: string
  /** What the half beside shows now. */
  path: string
  /** Whether it stands before the first half, after a swap. */
  first: boolean
  /** Goes up when the half has to start again. */
  run: number
  /**
   * 'alone': the first half was closed, and this one fills the window as it was, its text
   * being written included. 'leaving': the person went elsewhere; it is gone once what it
   * holds is saved. None after a reload: the address is that of the page it shows.
   */
  mode?: 'alone' | 'leaving'
}

/** What the two halves tell each other. */
export type BesideMessage =
  | { type: 'ready' | 'swap' | 'close' | 'cross' | 'sidebar' | 'signedOut' }
  | { type: 'at'; path: string; title: string }
  /** Opens something in the half that gets the message. */
  | { type: 'open'; path: string }
  /** Brings the keyboard to the half that gets the message. */
  | { type: 'focus' }
  /** Whether the half beside is on the screen, or waits for room, and has it all to itself. */
  | { type: 'shown'; shown: boolean; alone: boolean }

let beside: Beside | null = null
const listeners = new Set<() => void>()

function change(next: Beside | null) {
  beside = next
  try {
    if (next && !next.mode) sessionStorage.setItem(PLACE, JSON.stringify(next))
    else sessionStorage.removeItem(PLACE)
  } catch {
    // Storage is optional: the halves last until the page is reloaded.
  }
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Brings back the halves of this tab after a reload. */
export function restoreBeside(userId: string): void {
  if (framed || beside?.userId === userId) return
  let stored: Partial<Beside> | null = null
  try {
    stored = JSON.parse(sessionStorage.getItem(PLACE) ?? 'null') as Partial<Beside> | null
  } catch {
    // Unreadable: one half.
  }
  const own =
    stored?.userId === userId && typeof stored.path === 'string' && canFrame(stored.path)
      ? { userId, path: stored.path, first: stored.first === true, run: 0 }
      : null
  if (own || beside) change(own)
}

export const readBeside = () => beside
export const placeBeside = (path: string) => {
  if (beside && beside.path !== path && canFrame(path)) change({ ...beside, path })
}
export const swapHalves = () => {
  if (beside) change({ ...beside, first: !beside.first })
}
export const removeBeside = () => change(null)
export const setMode = (mode: Beside['mode']) => {
  if (beside && beside.mode !== mode) change({ ...beside, mode })
}
export const startBeside = (userId: string, path: string) => {
  ready = false
  change({ userId, path, first: beside?.first ?? false, run: (beside?.run ?? 0) + 1 })
}

let ready = false
/** Whether the half beside answers; until then it starts again on what it should show. */
export const besideReady = () => ready
export const setBesideReady = (next: boolean) => {
  ready = next
}

export function useBeside(): Beside | null {
  return useSyncExternalStore(subscribe, readBeside)
}

/** Whether both halves are on the screen. */
export function useSplit(): boolean {
  const wide = useMediaQuery(WIDE)
  const now = useBeside()
  return now !== null && !now.mode && wide
}

/** Whether the half beside fills the window: the first one shows no page. */
export const useAlone = () => useBeside()?.mode === 'alone'

let whole = false
/** In the half beside: whether it has the window to itself. */
export const setWhole = (next: boolean) => {
  if (whole === next) return
  whole = next
  for (const listener of listeners) listener()
}

/** Whether this page has half of the window: panels then open over it, never as a third column. */
export function useHalf(): boolean {
  const split = useSplit()
  const alone = useSyncExternalStore(subscribe, () => whole)
  return split || (framed && !alone)
}

/** The share of the width that the first half keeps, a choice of the browser. */
export function readShare(): number {
  try {
    const value = Number(localStorage.getItem(SHARE))
    if (value > 0 && value < 1) return value
  } catch {
    // Storage is optional.
  }
  return 0.5
}

export function saveShare(share: number): void {
  try {
    localStorage.setItem(SHARE, String(share))
  } catch {
    // Storage is optional.
  }
}

/** The window of the half beside, or the one of the first half when asked from beside. */
export function otherHalf(): Window | null {
  if (framed) return window.parent
  return (
    document.querySelector<HTMLIFrameElement>(`iframe[name="${BESIDE_FRAME}"]`)?.contentWindow ??
    null
  )
}

/**
 * Tells the other half at once, not in a later turn as postMessage would: the next key a
 * person presses after changing half has to land in the right one.
 */
export function tell(message: BesideMessage): void {
  try {
    otherHalf()?.dispatchEvent(
      new MessageEvent('message', {
        data: { beside: message },
        origin: window.location.origin,
        source: window,
      }),
    )
  } catch {
    // The frame shows a page of a proxy instead of the app: nobody listens there.
  }
}

export function onTold(listener: (message: BesideMessage) => void): () => void {
  const receive = (event: MessageEvent<unknown>) => {
    if (event.origin !== window.location.origin || event.source !== otherHalf()) return
    const data = event.data as { beside?: BesideMessage } | null
    if (data?.beside) listener(data.beside)
  }
  window.addEventListener('message', receive)
  return () => window.removeEventListener('message', receive)
}
