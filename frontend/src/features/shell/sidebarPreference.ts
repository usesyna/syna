import { useCallback, useEffect, useState } from 'react'

const keyOf = (userId: string) => `syna.sidebarCollapsed.${userId}`

export const sidebarModeKey = (userId: string) => `syna.sidebar.mode.${userId}`

export function readSoloSidebar(userId: string) {
  try {
    return localStorage.getItem(sidebarModeKey(userId)) === 'solo'
  } catch {
    return false
  }
}

/** Whether this person left the sidebar collapsed; open when storage is unavailable. */
export function readSidebarCollapsed(userId: string): boolean {
  try {
    return localStorage.getItem(keyOf(userId)) === '1'
  } catch {
    return false
  }
}

export function rememberSidebarCollapsed(userId: string, collapsed: boolean): void {
  try {
    if (collapsed) localStorage.setItem(keyOf(userId), '1')
    else localStorage.removeItem(keyOf(userId))
  } catch {
    // storage unavailable: the choice lasts until the page is reloaded
  }
}

/**
 * ⌘\ or Ctrl+\, anywhere in the app. The key is matched by what it types or by
 * its place on the keyboard, since layouts that type a backslash with other
 * keys (Italian, for one) still have the key.
 */
export function isSidebarShortcut(event: KeyboardEvent): boolean {
  return (event.metaKey || event.ctrlKey) && (event.key === '\\' || event.code === 'Backslash')
}

/** The collapsed state of the sidebar of a person, kept in the browser. */
export function useSidebarCollapsed(userId: string): [boolean, (collapsed: boolean) => void] {
  const [collapsed, setCollapsed] = useState(() => readSidebarCollapsed(userId))
  // Someone else signing in on the same browser has a preference of their own.
  const [seen, setSeen] = useState(userId)
  if (seen !== userId) {
    setSeen(userId)
    setCollapsed(readSidebarCollapsed(userId))
  }
  const set = useCallback(
    (next: boolean) => {
      setCollapsed(next)
      rememberSidebarCollapsed(userId, next)
    },
    [userId],
  )
  return [collapsed, set]
}

/** Toggles the sidebar with the shortcut, while it can be collapsed. */
export function useSidebarShortcut(enabled: boolean, toggle: () => void) {
  useEffect(() => {
    if (!enabled) return
    function onKeyDown(event: KeyboardEvent) {
      if (!isSidebarShortcut(event)) return
      event.preventDefault()
      toggle()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [enabled, toggle])
}
