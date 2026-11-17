import { useCallback, useEffect, useState } from 'react'

/** Counts seconds down once started: for the wait a refused attempt asks for. */
export function useCountdown() {
  const [state, setState] = useState<{ until: number; now: number } | null>(null)
  const active = state !== null
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(
      () => setState((current) => current && { ...current, now: Date.now() }),
      1000,
    )
    return () => window.clearInterval(timer)
  }, [active])
  const start = useCallback((seconds: number) => {
    const now = Date.now()
    setState({ until: now + seconds * 1000, now })
  }, [])
  const clear = useCallback(() => setState(null), [])
  const remaining = state ? Math.max(0, Math.ceil((state.until - state.now) / 1000)) : 0
  return { remaining, start, clear }
}
