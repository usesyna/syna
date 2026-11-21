import { useEffect } from 'react'
import { matchPath, useLocation, useNavigate } from 'react-router'
import { paths } from '@/lib/paths'
import { askPaths } from './paths'

export const NEW_QUESTION_ID = 'ask-new-question'

/** ⌘J or Ctrl+J, anywhere in a workspace: a new question, the composer ready. */
export function isAskShortcut(event: KeyboardEvent): boolean {
  return (
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'j'
  )
}

/**
 * ⌘/ or Ctrl+/ on the Ask screen: where to search. Shift is allowed, since on
 * some keyboards (Italian, German) the slash is typed with it.
 */
export function isScopeShortcut(event: KeyboardEvent): boolean {
  return (event.metaKey || event.ctrlKey) && !event.altKey && event.key === '/'
}

/** ⌘⇧Y or Ctrl+Shift+Y on the Ask screen: show or hide history. */
export function isHistoryShortcut(event: KeyboardEvent): boolean {
  return (
    (event.metaKey || event.ctrlKey) && !event.altKey && event.shiftKey && event.code === 'KeyY'
  )
}

export function useAskShortcut(workspaceSlug: string | undefined, allWorkspaces = false) {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()
  useEffect(() => {
    if (!workspaceSlug) return
    const home = paths.ask(workspaceSlug)
    const conversation = askPaths.conversation(workspaceSlug, ':conversationId')
    function onKeyDown(event: KeyboardEvent) {
      if (!isAskShortcut(event)) return
      event.preventDefault()
      const destination = allWorkspaces ? home + '?scope=all' : home
      if (matchPath(home, pathname) && pathname + search === destination)
        document.getElementById('ask-question')?.focus()
      else if (matchPath(conversation, pathname)) document.getElementById(NEW_QUESTION_ID)?.click()
      else void navigate(destination)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [workspaceSlug, pathname, search, navigate, allWorkspaces])
}
