import { EyeOff, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { MessageBody } from '../message/MessageBody'
import { dismissLine, useLines } from './ephemeral'

/**
 * What only this person sees: a bot's answer to their command, or the app's
 * reply to one. Quiet lines above the composer, each with its own close button.
 */
export function EphemeralLines({
  conversationId,
  threadRootId = null,
  me,
  className,
}: {
  conversationId: string
  threadRootId?: string | null
  me: string
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const lines = useLines(conversationId, threadRootId)
  if (!lines.length) return null
  return (
    <div className={cn('grid gap-1.5', className)}>
      {lines.map((line) => (
        // An opaque base under the tint: the lines float over the messages.
        <div key={line.id} className="rounded-md bg-surface shadow-pop">
          <div
            role={line.tone === 'problem' ? 'alert' : 'status'}
            className={cn(
              'relative flex items-start gap-2.5 rounded-md border border-dashed py-2 pr-9 pl-3 text-sm',
              line.tone === 'problem'
                ? 'border-warning-text/40 bg-warning-soft text-warning-text'
                : 'border-border-control bg-subtle text-fg-muted',
            )}
          >
            <EyeOff aria-hidden className="mt-0.5 size-3.5 shrink-0 opacity-70" />
            <div className="min-w-0 flex-1">
              <p className="text-xs font-medium opacity-80">
                {line.from ? t('commands.onlyYouFrom', { name: line.from }) : t('commands.onlyYou')}
              </p>
              {line.tone === 'problem' || !line.from ? (
                <p className="mt-0.5 break-words whitespace-pre-line">{line.body}</p>
              ) : (
                <MessageBody body={line.body} me={me} className="mt-0.5 text-sm" />
              )}
              {line.action ? (
                <button
                  type="button"
                  onClick={() => {
                    line.action!.run()
                    dismissLine(line.id)
                  }}
                  className="mt-1 cursor-pointer text-xs font-semibold underline underline-offset-2 hover:no-underline focus-visible:shadow-focus focus-visible:outline-none"
                >
                  {line.action.label}
                </button>
              ) : null}
            </div>
            <button
              type="button"
              aria-label={t('commands.dismiss')}
              onClick={() => dismissLine(line.id)}
              className="absolute top-1.5 right-1.5 grid size-6 cursor-pointer place-items-center rounded-sm opacity-70 hover:bg-black/5 hover:opacity-100 focus-visible:shadow-focus focus-visible:outline-none"
            >
              <X aria-hidden className="size-3.5" />
            </button>
          </div>
        </div>
      ))}
    </div>
  )
}
