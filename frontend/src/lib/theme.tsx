import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
// Every page carries its layout from the start.
import './layout'

export type ThemePreference = 'light' | 'dark' | 'system'
/** Glass follows the system setting for reduced transparency, or is always solid. */
export type TransparencyPreference = 'system' | 'reduced'

const STORAGE_KEY = 'syna.theme'
const TRANSPARENCY_KEY = 'syna.transparency'
const DARK_QUERY = '(prefers-color-scheme: dark)'

interface ThemeContextValue {
  theme: ThemePreference
  resolvedTheme: 'light' | 'dark'
  setTheme: (theme: ThemePreference) => void
  transparency: TransparencyPreference
  setTransparency: (transparency: TransparencyPreference) => void
}

const ThemeContext = createContext<ThemeContextValue | null>(null)

function readStoredTheme(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    if (value === 'light' || value === 'dark' || value === 'system') return value
  } catch {
    // storage unavailable
  }
  return 'system'
}

// Development only: ?theme=light|dark forces a theme for screenshots without saving it.
function readQueryTheme(): ThemePreference | null {
  if (!import.meta.env.DEV) return null
  const value = new URLSearchParams(window.location.search).get('theme')
  return value === 'light' || value === 'dark' || value === 'system' ? value : null
}

function readStoredTransparency(): TransparencyPreference {
  try {
    if (localStorage.getItem(TRANSPARENCY_KEY) === 'reduced') return 'reduced'
  } catch {
    // storage unavailable
  }
  return 'system'
}

// Development only: ?glass=off shows the solid fallback without saving it.
function readQueryTransparency(): TransparencyPreference | null {
  if (!import.meta.env.DEV) return null
  return new URLSearchParams(window.location.search).get('glass') === 'off' ? 'reduced' : null
}

function systemPrefersDark(): boolean {
  return window.matchMedia(DARK_QUERY).matches
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemePreference>(
    () => readQueryTheme() ?? readStoredTheme(),
  )
  const [systemDark, setSystemDark] = useState(systemPrefersDark)
  const [transparency, setTransparencyState] = useState<TransparencyPreference>(
    () => readQueryTransparency() ?? readStoredTransparency(),
  )

  useEffect(() => {
    const media = window.matchMedia(DARK_QUERY)
    const onChange = () => setSystemDark(media.matches)
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])

  // Another tab, or the other half of this one, changed it.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === STORAGE_KEY) setThemeState(readStoredTheme())
      else if (event.key === TRANSPARENCY_KEY) setTransparencyState(readStoredTransparency())
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  const resolvedTheme = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme
  }, [resolvedTheme])

  useEffect(() => {
    const root = document.documentElement
    if (transparency === 'reduced') root.dataset.transparency = 'reduced'
    else delete root.dataset.transparency
  }, [transparency])

  const setTheme = useCallback((next: ThemePreference) => {
    setThemeState(next)
    try {
      localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // storage unavailable
    }
  }, [])

  const setTransparency = useCallback((next: TransparencyPreference) => {
    setTransparencyState(next)
    try {
      if (next === 'reduced') localStorage.setItem(TRANSPARENCY_KEY, next)
      else localStorage.removeItem(TRANSPARENCY_KEY)
    } catch {
      // storage unavailable
    }
  }, [])

  const value = useMemo(
    () => ({ theme, resolvedTheme, setTheme, transparency, setTransparency }),
    [theme, resolvedTheme, setTheme, transparency, setTransparency],
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

/** The theme shown: light outside a ThemeProvider. */
export function useResolvedTheme(): 'light' | 'dark' {
  return useContext(ThemeContext)?.resolvedTheme ?? 'light'
}

export function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext)
  if (!context) throw new Error('useTheme must be used inside ThemeProvider')
  return context
}
