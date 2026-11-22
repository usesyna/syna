import { createContext, useCallback, useContext, useRef, useState } from 'react'
import type { ReactNode } from 'react'

const AnnounceContext = createContext<(message: string) => void>(() => {})

/**
 * A polite live region for what happens without a visible confirmation:
 * a card moved to another column, cells pasted, a row added.
 */
export function Announcer({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState('')
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const announce = useCallback((next: string) => {
    // Clearing first makes a repeated message heard again.
    setMessage('')
    if (timer.current) clearTimeout(timer.current)
    timer.current = setTimeout(() => setMessage(next), 50)
  }, [])
  return (
    <AnnounceContext.Provider value={announce}>
      {children}
      {/* Status is implicitly polite. An explicit aria-live makes Radix walk into the
          editor to hide siblings, which ProseMirror treats as changes to its blocks. */}
      <div role="status" className="sr-only" data-database-announcer="">
        {message}
      </div>
    </AnnounceContext.Provider>
  )
}

export function useAnnounce(): (message: string) => void {
  return useContext(AnnounceContext)
}
