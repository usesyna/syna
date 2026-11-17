import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Kbd } from '@/components/ui/Kbd'

export interface UndoMessage {
  id: number
  text: string
  undo: () => void
}

interface UndoToastProps {
  message: UndoMessage | null
  onDismiss: () => void
  /** Milliseconds before it goes away on its own. */
  duration?: number
}

/** The last action, with a way back: a button and the "z" key. */
export function UndoToast({ message, onDismiss, duration = 6000 }: UndoToastProps) {
  const { t } = useTranslation('memories')

  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(onDismiss, duration)
    return () => window.clearTimeout(timer)
  }, [message, onDismiss, duration])

  if (!message) return null
  return (
    <div
      key={message.id}
      role="status"
      className="fixed bottom-5 left-1/2 z-40 flex -translate-x-1/2 items-center gap-3 rounded-md bg-inverse py-2 pr-2 pl-4 text-sm text-fg-inverse shadow-dialog transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-y-2 starting:opacity-0 motion-reduce:transition-none"
    >
      <span>{message.text}</span>
      <button
        type="button"
        onClick={() => {
          message.undo()
          onDismiss()
        }}
        className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-sm px-2 font-semibold hover:bg-fg-inverse/10"
      >
        {t('undo.action')}
        <Kbd tone="inverse">z</Kbd>
      </button>
    </div>
  )
}
