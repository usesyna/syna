import { useCallback, useEffect, useRef } from 'react'

type FocusStart = (typed: string) => void

/**
 * Hands the cursor from a title to its body on Enter. Until the body has synced, what is typed
 * is kept for it instead of landing in the title, however long that takes. Focus moving
 * elsewhere lets the keys go; Escape gives them back to the title.
 */
export function useTitleFocus() {
  const body = useRef<FocusStart | null | undefined>(undefined)
  const pending = useRef<{ title: HTMLTextAreaElement; release: () => string } | null>(null)

  useEffect(() => () => void pending.current?.release(), [])

  function requestFocus(title: HTMLTextAreaElement) {
    pending.current?.release()
    const active = document.activeElement
    if (!title.isConnected || (active !== title && active !== document.body)) return
    if (body.current !== undefined) {
      body.current?.('')
      return
    }

    let typed = ''
    const keep = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return
      if (event.key === 'Escape') {
        // Only the hold ends: the panel or dialog around the title stays open.
        event.preventDefault()
        event.stopPropagation()
        release()
        if (title.isConnected && document.activeElement === document.body) title.focus()
        return
      }
      if (event.key.length === 1) typed += event.key
      else if (event.key === 'Backspace') typed = typed.slice(0, -1)
      else return
      event.preventDefault()
    }
    const release = () => {
      window.removeEventListener('keydown', keep, true)
      document.removeEventListener('focusin', release, true)
      window.removeEventListener('pointerdown', release, true)
      window.removeEventListener('blur', release)
      pending.current = null
      return typed
    }
    pending.current = { title, release }
    window.addEventListener('keydown', keep, true)
    document.addEventListener('focusin', release, true)
    window.addEventListener('pointerdown', release, true)
    window.addEventListener('blur', release)
    title.blur()
  }

  const onEditorReady = useCallback((focusStart: FocusStart | null) => {
    body.current = focusStart
    const request = pending.current
    if (request) {
      const typed = request.release()
      if (request.title.isConnected && document.activeElement === document.body) {
        if (focusStart) focusStart(typed)
        else request.title.focus()
      }
    }
    return () => {
      body.current = undefined
    }
  }, [])

  return { requestFocus, onEditorReady }
}
