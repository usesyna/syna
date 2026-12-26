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
      className="glass fixed bottom-[calc(var(--space-5)+var(--bottom-inset))] left-1/2 z-(--z-toast) flex min-h-11 -translate-x-1/2 items-center gap-2 rounded-lg py-1.5 pr-1.5 pl-4 text-sm font-medium text-fg anim-pop"
    >
      <span>{message.text}</span>
      <button
        type="button"
        onClick={() => {
          message.undo()
          onDismiss()
        }}
        className="press inline-flex h-(--control-sm) cursor-pointer items-center gap-1.5 rounded-md px-2 font-semibold text-secondary-text transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none"
      >
        {t('undo.action')}
        <Kbd>z</Kbd>
      </button>
    </div>
  )
}
