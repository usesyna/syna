import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { typedIn } from '@/features/app/fieldTyping'
import { keepText, unreached } from '@/features/app/waiting'
import { errorMessage } from '@/api/errors'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useUpdatePage } from '../api'
import type { PageOut } from '../api'
import { heldForAnother, takeEarlyTyping } from './earlyTyping'
import { TypingHistory } from './typingHistory'
import type { FieldState } from './typingHistory'

const SAVE_AFTER_MS = 600
const defaultTitleSize = 'text-3xl leading-tight font-bold tracking-display sm:text-4xl'

interface TitleFieldProps {
  page: PageOut
  editable: boolean
  autoFocus?: boolean
  /** The creation whose early keys this new title takes (./earlyTyping). */
  typing?: number
  className?: string
  /** Enter moves on to the text, with what was already typed for it. */
  onEnter: (title: HTMLTextAreaElement, typed?: string) => void
  /** Reports whether a change of title is waiting to be stored. */
  onPendingChange: (pending: boolean) => void
}

/** The text cut to the field's limit, never between the two halves of a character. */
function withinLength(text: string, limit: number): string {
  if (limit < 0 || text.length <= limit) return text
  const cut = text.slice(0, limit)
  return /[\uD800-\uDBFF]$/.test(cut) ? cut.slice(0, -1) : cut
}

/** The title of the page: a heading for readers, a field for editors, saved as one types. */
export function TitleField({
  page,
  editable,
  autoFocus,
  typing,
  className,
  onEnter,
  onPendingChange,
}: TitleFieldProps) {
  const titleClasses = cn('font-display text-balance wrap-anywhere', className ?? defaultTitleSize)
  const { t } = useTranslation('pages')
  const notify = useToast()
  const update = useUpdatePage()
  const field = useRef<HTMLTextAreaElement>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // The title on its way to the server: Enter saves it and the blur that follows must not again.
  const saving = useRef<string | null>(null)
  const history = useRef(new TypingHistory())
  // What undo brought back, which may be of others.
  const restored = useRef<string | null>(null)
  const [draft, setDraft] = useState(page.title)
  const [focused, setFocused] = useState(false)
  // Someone else renamed the page: follow, unless this person is typing.
  const [seen, setSeen] = useState(page.title)
  if (page.title !== seen) {
    setSeen(page.title)
    if (!focused) setDraft(page.title)
  }

  const pending = draft.trim() !== page.title || update.isPending
  useEffect(() => onPendingChange(pending), [pending, onPendingChange])

  // The field grows with the title, like the heading it stands for. It is not controlled: React
  // would rewrite its text at every key. The text is only written when it differs: a line break
  // pasted in, or a rename from elsewhere, which the undo history cannot go back across.
  useLayoutEffect(() => {
    const element = field.current
    if (!element) return
    if (element.value !== draft) {
      if (element.value.replace(/\n/g, ' ') !== draft) history.current.clear()
      element.value = draft
    }
    element.style.height = 'auto'
    element.style.height = `${element.scrollHeight}px`
  }, [draft, editable])
  useLayoutEffect(() => {
    const element = field.current
    if (!element || typeof ResizeObserver === 'undefined') return
    let width = element.clientWidth
    let frame = 0
    const resize = new ResizeObserver(() => {
      if (width === element.clientWidth) return
      width = element.clientWidth
      cancelAnimationFrame(frame)
      // Resizing the observed field during delivery can trigger a second layout in the same frame.
      frame = requestAnimationFrame(() => {
        element.style.height = 'auto'
        element.style.height = `${element.scrollHeight}px`
      })
    })
    resize.observe(element)
    return () => {
      resize.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [editable])

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    [],
  )

  // A new page's title takes focus once, with what was typed while the page was being created.
  const focusedOnce = useRef(false)
  const focusNew = useEffectEvent((element: HTMLTextAreaElement) => {
    // A newer page is being created: its keys stay where they are, and so does focus.
    if (heldForAnother(typing)) return
    const early = takeEarlyTyping(typing)
    const value = withinLength(
      `${element.value}${early.title}`.replace(/\n/g, ' '),
      element.maxLength,
    )
    if (early.title) {
      element.value = value
      change(value)
    }
    element.focus()
    element.setSelectionRange(value.length, value.length)
    if (early.body !== null) {
      save(value)
      onEnter(element, early.body)
    }
  })

  useLayoutEffect(() => {
    const element = field.current
    if (!autoFocus || !element || focusedOnce.current) return
    focusedOnce.current = true
    focusNew(element)
  }, [autoFocus, editable])

  function change(value: string) {
    setDraft(value)
    if (timer.current) clearTimeout(timer.current)
    timer.current = setTimeout(() => save(value), SAVE_AFTER_MS)
  }

  /** Undo and redo from the title's own history; the browser's is left alone. */
  function step(direction: 'undo' | 'redo') {
    const element = field.current
    if (!element) return
    const current: FieldState = {
      value: element.value,
      start: element.selectionStart,
      end: element.selectionEnd,
    }
    const state = history.current[direction](current)
    if (!state) return
    element.value = state.value
    restored.current = state.value.trim()
    element.setSelectionRange(state.start, state.end)
    change(state.value)
  }
  // The browser's Edit menu asks through the field's events.
  const stepFromMenu = useEffectEvent(step)

  // Every edit of the title goes into its own history (./typingHistory), so that undo takes
  // back what was typed in one run whatever else the page changed meanwhile.
  useEffect(() => {
    const element = field.current
    if (!element) return
    const before = (event: InputEvent) => {
      if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') {
        event.preventDefault()
        stepFromMenu(event.inputType === 'historyUndo' ? 'undo' : 'redo')
        return
      }
      history.current.before(event.inputType, {
        value: element.value,
        start: element.selectionStart,
        end: element.selectionEnd,
      })
    }
    const after = (event: Event) => {
      if (event instanceof InputEvent && !event.inputType.startsWith('history')) {
        history.current.after(event.inputType, element.selectionEnd)
      }
    }
    element.addEventListener('beforeinput', before)
    element.addEventListener('input', after)
    return () => {
      element.removeEventListener('beforeinput', before)
      element.removeEventListener('input', after)
    }
  }, [editable])

  function save(value: string) {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    const title = value.trim()
    if (title === page.title || title === saving.current) return
    saving.current = title
    // Where there was no title, all of it is of who writes it.
    const typed = typedIn(title) ?? (page.title || title === restored.current ? '' : title)
    update.mutate(
      { pageId: page.id, title },
      {
        onError: (error) => {
          if (unreached(error))
            void keepText(page.id, { typed, whole: title }, false).catch(() => {})
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) })
        },
        // A failed save can be tried again.
        onSettled: () => {
          if (saving.current === title) saving.current = null
        },
      },
    )
  }

  if (!editable) {
    return (
      <h1 className={titleClasses}>
        {page.title || <span className="text-fg-subtle">{t('untitled')}</span>}
      </h1>
    )
  }

  return (
    <>
      {/* The stored title: a heading changing at every key would break the runs of undo too. */}
      <h1 className="sr-only">{page.title || t('untitled')}</h1>
      <textarea
        ref={field}
        rows={1}
        maxLength={255}
        aria-label={t('page.titleLabel')}
        placeholder={t('untitled')}
        onFocus={() => setFocused(true)}
        onChange={(event) => change(event.target.value.replace(/\n/g, ' '))}
        onBlur={() => {
          setFocused(false)
          history.current.pause()
          save(draft)
        }}
        onKeyDown={(event) => {
          const mod = event.metaKey || event.ctrlKey
          const key = event.key.toLowerCase()
          if (mod && !event.altKey && (key === 'z' || (key === 'y' && event.ctrlKey))) {
            event.preventDefault()
            step(key === 'z' && !event.shiftKey ? 'undo' : 'redo')
            return
          }
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault()
            save(draft)
            onEnter(event.currentTarget)
          }
        }}
        className={`${titleClasses} block w-full resize-none overflow-hidden bg-transparent p-0 text-fg outline-none placeholder:text-fg-disabled`}
      />
    </>
  )
}
