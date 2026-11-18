import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useUpdatePage } from '../api'
import type { PageOut } from '../api'

const SAVE_AFTER_MS = 600
const titleClasses =
  'font-display text-3xl leading-tight font-bold tracking-display text-balance sm:text-4xl'

interface TitleFieldProps {
  page: PageOut
  editable: boolean
  autoFocus?: boolean
  /** Enter moves on to the text. */
  onEnter: () => void
  /** Reports whether a change of title is waiting to be stored. */
  onPendingChange: (pending: boolean) => void
}

/** The title of the page: a heading for readers, a field for editors, saved as one types. */
export function TitleField({
  page,
  editable,
  autoFocus,
  onEnter,
  onPendingChange,
}: TitleFieldProps) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const update = useUpdatePage()
  const field = useRef<HTMLTextAreaElement>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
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
  // rewrites a controlled textarea's text at every key, and the browser's undo then takes the
  // title back one letter at a time. So the text is only written when it differs.
  useLayoutEffect(() => {
    const element = field.current
    if (!element) return
    if (element.value !== draft) element.value = draft
    element.style.height = 'auto'
    element.style.height = `${element.scrollHeight}px`
  }, [draft, editable])

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    [],
  )

  function save(value: string) {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    const title = value.trim()
    if (title === page.title) return
    update.mutate(
      { pageId: page.id, title },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) }),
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
        autoFocus={autoFocus}
        maxLength={255}
        aria-label={t('page.titleLabel')}
        placeholder={t('untitled')}
        onFocus={() => setFocused(true)}
        onChange={(event) => {
          const value = event.target.value.replace(/\n/g, ' ')
          setDraft(value)
          if (timer.current) clearTimeout(timer.current)
          timer.current = setTimeout(() => save(value), SAVE_AFTER_MS)
        }}
        onBlur={() => {
          setFocused(false)
          save(draft)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault()
            save(draft)
            onEnter()
          }
        }}
        className={`${titleClasses} block w-full resize-none overflow-hidden bg-transparent p-0 text-fg outline-none placeholder:text-fg-disabled`}
      />
    </>
  )
}
