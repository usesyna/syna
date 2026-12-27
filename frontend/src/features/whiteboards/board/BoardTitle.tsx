import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useRenameWhiteboard } from '../api'
import type { Whiteboard } from '../api'

const SAVE_AFTER_MS = 600
// Set like the current crumb of the top bar, which it stands in for.
const titleClasses = 'text-sm leading-6.5 font-semibold'

/**
 * The title of the board, in the top bar. Readers get it from the breadcrumb and
 * a heading for assistive technology; editors get a field in place of the
 * current crumb (see whiteboard.css), saved as they type.
 */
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

  if (!editable) return <h1 className="sr-only">{board.title || t('untitled')}</h1>

  return (
    <>
      <h1 className="sr-only">{draft.trim() || t('untitled')}</h1>
      {/* The field is as wide as its text, so the level follows the title. */}
      <span
        data-board-title
        className="inline-grid max-w-[min(40ch,45vw)] phone:max-w-[30vw] min-w-0 shrink-0 [&>*]:col-start-1 [&>*]:row-start-1"
      >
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
          className={`${titleClasses} h-6.5 w-full min-w-24 text-ellipsis rounded-sm bg-transparent px-1.5 text-fg transition-colors duration-(--duration-fast) ease-out outline-none placeholder:font-medium placeholder:text-fg-subtle hover:bg-glass-hover focus-visible:bg-glass-control focus-visible:shadow-focus`}
        />
      </span>
    </>
  )
}
