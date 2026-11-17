import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { paths } from '@/lib/paths'

/** ⌘J or Ctrl+J, anywhere in a workspace: a new question, the composer ready. */
export function isAskShortcut(event: KeyboardEvent): boolean {
  return (
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'j'
  )
}

export function useAskShortcut(workspaceSlug: string | undefined) {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  useEffect(() => {
    if (!workspaceSlug) return
    const home = paths.ask(workspaceSlug)
    function onKeyDown(event: KeyboardEvent) {
      if (!isAskShortcut(event)) return
      event.preventDefault()
      if (pathname === home) document.getElementById('ask-question')?.focus()
      else void navigate(home)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [workspaceSlug, pathname, navigate])
}
