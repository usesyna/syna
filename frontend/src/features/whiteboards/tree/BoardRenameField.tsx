import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useRenameWhiteboard } from '../api'
import type { Whiteboard } from '../api'

/** Renames a whiteboard in place, in the tree. */
export function BoardRenameField({
  board,
  onDone,
}: {
  board: Pick<Whiteboard, 'id' | 'title'>
  onDone: () => void
}) {
  const { t } = useTranslation('whiteboards')
  const notify = useToast()
  const rename = useRenameWhiteboard()
  const [value, setValue] = useState(board.title)

  function save() {
    onDone()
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

  return (
    <input
      autoFocus
      aria-label={t('rename.label')}
      value={value}
      maxLength={255}
      placeholder={t('untitled')}
      onChange={(event) => setValue(event.target.value)}
      onFocus={(event) => event.target.select()}
      onBlur={save}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          save()
        } else if (event.key === 'Escape') {
          event.preventDefault()
          onDone()
        }
      }}
      className="h-6 min-w-0 flex-1 rounded-xs border border-border-control bg-surface px-1.5 text-sm font-medium text-fg outline-none focus-visible:border-focus"
    />
  )
}
