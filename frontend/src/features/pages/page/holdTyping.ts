import { useCallback, useEffect, useRef } from 'react'

/**
 * Puts the cursor at the start of the body and writes there what was typed. With `focus` false
 * the text is written and focus stays where the person moved it.
 */
type FocusStart = (typed: string, focus: boolean) => void

interface Handoff {
  title: HTMLTextAreaElement
  /** Takes the keys until the body is ready; null once focus moved elsewhere. */
  input: HTMLTextAreaElement | null
  /** What was typed before focus moved elsewhere, still for the body. */
  typed: string
  composing: boolean
  /** Stops listening, leaving the input in place until focus has moved on. */
  detach: () => void
  /** Stops listening and removes the input. */
  stop: () => void
}

/**
 * Hands the cursor from a title to its body on Enter. Until the body has synced, a hidden field
 * next to the title takes what is typed, composed or pasted, however long that takes, and the
 * body receives it. Focus moving elsewhere keeps the text for the body without taking focus
 * back; Escape gives the keys back to the title. `active` false, or the title leaving the page,
 * ends the handoff.
 */
export function useTitleFocus(active = true) {
  const body = useRef<FocusStart | null | undefined>(undefined)
  const pending = useRef<Handoff | null>(null)
  const activeRef = useRef(active)

  /** Ends the handoff, dropping what was typed; the title gets the keys back if they were held. */
  const cancel = useCallback((refocus: boolean) => {
    const handoff = pending.current
    if (!handoff) return
    const held = handoff.input !== null && document.activeElement === handoff.input
    handoff.detach()
    if (refocus && held && handoff.title.isConnected) handoff.title.focus()
    handoff.stop()
  }, [])

  /** Gives what was typed to the body, focusing it when the keys were still held. */
  const finish = useCallback((focusStart: FocusStart | null) => {
    const handoff = pending.current
    if (!handoff) return
    const { title, input } = handoff
    const held = input !== null && document.activeElement === input
    const typed = input ? input.value : handoff.typed
    // The input goes after the body or the title took focus, so a phone keeps its keyboard open.
    handoff.detach()
    if (title.isConnected) {
      if (focusStart) {
        if (held || typed) focusStart(typed, held)
      } else if (held) {
        title.focus()
      }
    }
    handoff.stop()
  }, [])

  useEffect(() => {
    activeRef.current = active
    if (!active) cancel(true)
  }, [active, cancel])
  // A new title can start the handoff while it mounts, before this effect. React may unmount and
  // mount the page again straight away (StrictMode does): only an unmount that lasts ends it.
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      queueMicrotask(() => {
        if (!mounted.current) cancel(false)
      })
    }
  }, [cancel])

  /** `extra` is text already typed for the body, before Enter reached the title. */
  function requestFocus(title: HTMLTextAreaElement, extra = '') {
    const previous = pending.current
    const typed =
      (previous?.title === title ? (previous.input?.value ?? previous.typed) : '') + extra
    cancel(false)
    const current = document.activeElement
    if (!title.isConnected || (current !== title && current !== document.body)) return
    if (body.current !== undefined) {
      body.current?.(typed, true)
      return
    }
    if (!activeRef.current) return

    const input = document.createElement('textarea')
    input.rows = 1
    input.value = typed
    input.autocomplete = 'off'
    input.spellcheck = false
    input.tabIndex = -1
    // 16px keeps phones from zooming in on focus.
    input.style.cssText =
      'position:absolute;width:1px;height:1px;padding:0;border:0;opacity:0;pointer-events:none;font-size:16px'

    const onKey = (event: KeyboardEvent) => {
      if (event.target !== input) return
      if (!title.isConnected) return cancel(false)
      if (event.key !== 'Escape' || event.isComposing) return
      // Only the handoff ends: the panel or dialog around the title stays open. The window sees
      // the key first, before a dialog that would move focus off the field.
      event.preventDefault()
      event.stopPropagation()
      cancel(true)
    }
    const onCompositionStart = () => {
      handoff.composing = true
    }
    const onCompositionEnd = () => {
      handoff.composing = false
      if (body.current !== undefined) finish(body.current)
    }
    // Focus went elsewhere: the keys go with it, the text already typed stays for the body.
    const leave = (event: Event) => {
      if (event.type === 'focusin' && event.target === input) return
      if (event.type === 'blur' && event.target !== event.currentTarget) return
      handoff.typed = input.value
      handoff.input = null
      // The field is gone, so no compositionend will come for a composition left open.
      handoff.composing = false
      detach()
      input.remove()
      // A body that became ready during the composition takes the text now.
      if (body.current !== undefined) finish(body.current)
      else if (!handoff.typed) handoff.stop()
    }
    const detach = () => {
      window.removeEventListener('keydown', onKey, true)
      input.removeEventListener('compositionstart', onCompositionStart)
      input.removeEventListener('compositionend', onCompositionEnd)
      document.removeEventListener('focusin', leave, true)
      window.removeEventListener('pointerdown', leave, true)
      window.removeEventListener('blur', leave)
    }
    const handoff: Handoff = {
      title,
      input,
      typed: '',
      composing: false,
      detach,
      stop: () => {
        detach()
        input.remove()
        if (pending.current === handoff) pending.current = null
      },
    }
    pending.current = handoff
    title.after(input)
    input.focus({ preventScroll: true })
    input.setSelectionRange(typed.length, typed.length)
    window.addEventListener('keydown', onKey, true)
    input.addEventListener('compositionstart', onCompositionStart)
    input.addEventListener('compositionend', onCompositionEnd)
    document.addEventListener('focusin', leave, true)
    window.addEventListener('pointerdown', leave, true)
    window.addEventListener('blur', leave)
  }

  const onEditorReady = useCallback(
    (focusStart: FocusStart | null) => {
      body.current = focusStart
      // Text still being composed goes to the body once it is committed. Without a body there
      // is nothing to wait for: the title gets the keys back now.
      if (!focusStart || !pending.current?.composing) finish(focusStart)
      return () => {
        body.current = undefined
      }
    },
    [finish],
  )

  return { requestFocus, onEditorReady }
}
