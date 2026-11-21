import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { localDay } from '@/features/home/feed'

// Home and Inbox share the person's existing snoozes, including on an older installation.
const changes = new EventTarget()
const transient = new Map<string, string>()
function snapshot(key: string) {
  if (transient.has(key)) return transient.get(key)!
  try {
    return localStorage.getItem(key) ?? '{}'
  } catch {
    return '{}'
  }
}

function active(raw: string, today: string): Record<string, string> {
  try {
    return Object.fromEntries(
      Object.entries(JSON.parse(raw)).filter(
        (pair): pair is [string, string] => typeof pair[1] === 'string' && pair[1] > today,
      ),
    )
  } catch {
    return {}
  }
}

export function useInboxVisibility(userId: string) {
  const key = 'syna.home.snooze.' + userId
  const subscribe = useCallback(
    (notify: () => void) => {
      function storage(event: StorageEvent) {
        if (!event.key || event.key === key) {
          transient.delete(key)
          notify()
        }
      }
      changes.addEventListener(key, notify)
      window.addEventListener('storage', storage)
      return () => {
        changes.removeEventListener(key, notify)
        window.removeEventListener('storage', storage)
      }
    },
    [key],
  )
  const raw = useSyncExternalStore(subscribe, () => snapshot(key))
  const [today, setToday] = useState(() => localDay(new Date()))
  useEffect(() => {
    const tomorrow = new Date()
    tomorrow.setHours(24, 0, 0, 0)
    const timer = setTimeout(
      () => setToday(localDay(new Date())),
      tomorrow.getTime() - Date.now() + 1,
    )
    return () => clearTimeout(timer)
  }, [today])
  const hidden = useMemo(() => active(raw, today), [raw, today])
  function hide(id: string, until?: string) {
    const next = active(snapshot(key), today)
    if (until) next[id] = until
    else delete next[id]
    const value = JSON.stringify(next)
    try {
      localStorage.setItem(key, value)
      transient.delete(key)
    } catch {
      transient.set(key, value)
    }
    changes.dispatchEvent(new Event(key))
  }
  return { hidden, hide, today }
}
