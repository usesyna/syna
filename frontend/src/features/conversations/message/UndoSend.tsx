import { Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import type { Message } from '../api'

/** How long a message just sent can be taken back. */
export const UNDO_MS = 15_000

/** Under one's own message for a few seconds: takes it back, to write it better. */
export function UndoSend({ message, onUndo }: { message: Message; onUndo: () => void }) {
  const { t } = useTranslation('conversations')
  // By the clock of the server and of this computer together: never longer than it takes
  // from when it is first shown.
  const [open, setOpen] = useState(
    () => Date.now() - new Date(message.created_at).getTime() < UNDO_MS,
  )
  useEffect(() => {
    if (!open) return
    const left = UNDO_MS - (Date.now() - new Date(message.created_at).getTime())
    const timer = setTimeout(() => setOpen(false), Math.min(Math.max(left, 0), UNDO_MS))
    return () => clearTimeout(timer)
  }, [open, message.created_at])
  if (!open) return null
  return (
    <Button size="xs" variant="ghost" className="-ml-2 text-fg-subtle" onClick={onUndo}>
      <Undo2 aria-hidden />
      {t('actions.undoSend')}
    </Button>
  )
}
