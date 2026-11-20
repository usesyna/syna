import { useCallback, useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { settingsPaths } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import {
  lastSettingsPage,
  rememberReturnAddress,
  setSettingsSearchOpen,
  useSettingsSearchOpen,
} from './memory'
import { shortcutTarget } from './registry'

function isSettingsShortcut(event: KeyboardEvent): boolean {
  return (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key === ','
}

function inSettings(pathname: string): boolean {
  return pathname === settingsPaths.root || pathname.startsWith(`${settingsPaths.root}/`)
}

/**
 * ⌘, (Ctrl+, elsewhere) opens the settings of where the person is: a project's own from inside
 * it, otherwise the page of Settings seen last (the grouped list on a phone). Inside Settings
 * it searches every setting. Returns the same opening, for the account menu. Every address
 * outside Settings is remembered, so that "Back" returns there.
 */
export function useSettingsShortcut(): () => void {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()
  const phone = useMediaQuery(PHONE)
  const searching = useSettingsSearchOpen()
  const here = inSettings(pathname)

  useEffect(() => {
    if (!here) rememberReturnAddress(`${pathname}${search}`)
  }, [here, pathname, search])

  const open = useCallback(() => {
    const fallback = phone
      ? settingsPaths.root
      : (lastSettingsPage() ?? settingsPaths.you('profile'))
    void navigate(shortcutTarget(pathname, fallback))
  }, [navigate, pathname, phone])

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isSettingsShortcut(event)) return
      event.preventDefault()
      // Where the person is now, not when the listener was set: a second press may come
      // before the page of Settings has rendered.
      if (inSettings(window.location.pathname)) setSettingsSearchOpen(!searching)
      else open()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, searching])

  return open
}
