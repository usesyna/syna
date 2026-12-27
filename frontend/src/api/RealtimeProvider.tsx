import { useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react'
import type { ReactNode } from 'react'
import { doubtKept } from '@/lib/offline'
import { inApp } from '@/lib/server'
import { queryKeys, useMe } from './hooks'
import type { Me } from './hooks'
import { clearSessionData } from './session'
import { RealtimeClient } from './realtime'
import type { RealtimeFrame, RealtimeStatus } from './realtime'

/*
 * The realtime stream for React. One RealtimeProvider sits above the routes
 * and keeps a single WebSocket open while someone is signed in.
 *
 * For a feature:
 *
 *   useRealtime('message.created', (data, frame) => {
 *     queryClient.setQueryData(...)   // keep a cache fresh from the event
 *   })
 *   useRealtime(RESYNC, () => queryClient.invalidateQueries(...))  // after a gap
 *   const status = useRealtimeStatus()   // 'open', 'reconnecting', ...
 *   const send = useRealtimeSend()       // send({ type: 'typing', ... })
 *
 * Event names and payloads are documented by the domain that publishes them
 * (for conversations: backend syna.messaging). Handlers may change between
 * renders; the subscription stays the same.
 */

const RealtimeContext = createContext<RealtimeClient | null>(null)

// Signs of attention, so that presence reads "away" when the person is not here.
const AWAY_AFTER_MS = 5 * 60_000

export function RealtimeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const me = useMe().data
  const userId = me?.user.id ?? null
  const [client] = useState(
    () =>
      new RealtimeClient({
        // The session ended: the signed-in layout sends the person to sign in.
        onSignedOut: () => clearSessionData(queryClient),
      }),
  )

  useEffect(
    () => client.on('tenancy.changed', () => void queryClient.invalidateQueries()),
    [client, queryClient],
  )

  useEffect(() => {
    const doubt = () => {
      doubtKept()
      // Only what is confirmed again may be shown when the network falls.
      if (inApp) void queryClient.invalidateQueries()
    }
    const stops = ['access.changed', 'tenancy.changed'].map((type) => client.on(type, doubt))
    return () => stops.forEach((stop) => stop())
  }, [client, queryClient])

  useEffect(() => {
    if (!userId) return
    // Next tick: a mount that is undone at once (development, a quick navigation)
    // never opens a socket only to close it before it is established.
    const timer = setTimeout(
      () => client.start(queryClient.getQueryData<Me>(queryKeys.me)?.realtimeCursor),
      0,
    )
    return () => {
      clearTimeout(timer)
      client.stop()
    }
  }, [client, queryClient, userId])

  // Presence follows whether the tab is in use.
  useEffect(() => {
    if (!userId) return
    let state: 'active' | 'away' = 'active'
    let idle: ReturnType<typeof setTimeout> | undefined
    const set = (next: 'active' | 'away') => {
      if (next === state) return
      state = next
      client.send({ type: 'presence', state })
    }
    const active = () => {
      if (document.visibilityState === 'hidden') return set('away')
      set('active')
      clearTimeout(idle)
      idle = setTimeout(() => set('away'), AWAY_AFTER_MS)
    }
    const events = ['pointerdown', 'keydown', 'focus'] as const
    for (const event of events) window.addEventListener(event, active, { passive: true })
    document.addEventListener('visibilitychange', active)
    // A new connection starts active on the server.
    const off = client.onStatus((status) => {
      if (status === 'open') {
        state = 'active'
        active()
      }
    })
    active()
    return () => {
      for (const event of events) window.removeEventListener(event, active)
      document.removeEventListener('visibilitychange', active)
      clearTimeout(idle)
      off()
    }
  }, [client, userId])

  return <RealtimeContext.Provider value={client}>{children}</RealtimeContext.Provider>
}

function useClient(): RealtimeClient | null {
  return useContext(RealtimeContext)
}

/** Calls `handler` for every event of this type while the component is mounted. */
export function useRealtime<T = unknown>(
  type: string,
  handler: (data: T, frame: RealtimeFrame<T>) => void,
): void {
  const client = useClient()
  const latest = useRef(handler)
  useLayoutEffect(() => {
    latest.current = handler
  })
  useEffect(() => {
    if (!client) return
    return client.on(type, (frame) => latest.current(frame.data as T, frame as RealtimeFrame<T>))
  }, [client, type])
}

/** Where the stream stands, to show a quiet "reconnecting" when it matters. */
export function useRealtimeStatus(): RealtimeStatus {
  const client = useClient()
  return useSyncExternalStore(
    (notify) => client?.onStatus(notify) ?? (() => {}),
    () => client?.status ?? 'closed',
  )
}

/** Sends a client message on the stream; returns false while it is down. */
export function useRealtimeSend(): (
  message: { type: string } & Record<string, unknown>,
) => boolean {
  const client = useClient()
  return useCallback((message) => client?.send(message) ?? false, [client])
}
