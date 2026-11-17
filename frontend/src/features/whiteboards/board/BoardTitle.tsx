import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useRenameWhiteboard } from '../api'
import type { Whiteboard } from '../api'

const SAVE_AFTER_MS = 600
const titleClasses = 'font-display text-lg leading-snug font-semibold tracking-heading'

/** The title of the board: a heading for readers, a field for editors, saved as one types. */
export function BoardTitle({
  board,
  editable,
  autoFocus,
  onDone,
}: {
  board: Whiteboard
  editable: boolean
  autoFocus?: boolean
  /** Enter or Escape hands the keyboard back to the canvas. */
  onDone: () => void
}) {
  const { t } = useTranslation('whiteboards')
  const notify = useToast()
  const rename = useRenameWhiteboard()
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [draft, setDraft] = useState(board.title)
  const [focused, setFocused] = useState(false)
  // Someone else renamed the board: follow, unless this person is typing.
  const [seen, setSeen] = useState(board.title)
  if (board.title !== seen) {
    setSeen(board.title)
    if (!focused) setDraft(board.title)
  }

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
    if (title === board.title) return
    rename.mutate(
      { whiteboardId: board.id, title },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) }),
      },
    )
  }

  if (!editable) {
    return (
      <h1 className={`${titleClasses} min-w-0 truncate`}>
        {board.title || <span className="text-fg-subtle">{t('untitled')}</span>}
      </h1>
    )
  }

  return (
    <>
      <h1 className="sr-only">{draft.trim() || t('untitled')}</h1>
      {/* The field is as wide as its text, so the meta line follows the title. */}
      <span className="-mx-1.5 inline-grid max-w-full min-w-0 [&>*]:col-start-1 [&>*]:row-start-1">
        <span aria-hidden className={`${titleClasses} invisible truncate px-1.5 whitespace-pre`}>
          {draft || t('untitled')}
        </span>
        <input
          value={draft}
          size={1}
          autoFocus={autoFocus}
          maxLength={255}
          aria-label={t('board.titleLabel')}
          placeholder={t('untitled')}
          onFocus={(event) => {
            setFocused(true)
            if (autoFocus) event.target.select()
          }}
          onChange={(event) => {
            const value = event.target.value
            setDraft(value)
            if (timer.current) clearTimeout(timer.current)
            timer.current = setTimeout(() => save(value), SAVE_AFTER_MS)
          }}
          onBlur={() => {
            setFocused(false)
            save(draft)
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return
            if (event.key === 'Enter' || event.key === 'Escape') {
              event.preventDefault()
              save(draft)
              onDone()
            }
          }}
          className={`${titleClasses} w-full min-w-24 rounded-sm bg-transparent px-1.5 text-fg outline-none placeholder:text-fg-disabled hover:bg-subtle focus-visible:bg-subtle focus-visible:ring-2 focus-visible:ring-focus-soft`}
        />
      </span>
    </>
  )
}
