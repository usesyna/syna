import { ArrowUpRight, Video } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { buttonVariants } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import type { Message } from '@/features/conversations/api'
import { formatTime, fullMoment } from '@/features/conversations/time'
import { safeCallHref } from './links'

type Call = NonNullable<Message['call']>

/**
 * A call someone started: who, where it happens and one way in. Syna does not know
 * when a call ends, so the card never says whether it is still going.
 */
export function CallCard({
  call,
  name,
  createdAt,
  showTime,
  compact = false,
}: {
  call: Call
  /** Who started it. */
  name: string
  createdAt: string
  /** The row has no header with the time (a message grouped under the previous one). */
  showTime: boolean
  compact?: boolean
}) {
  const { t, i18n } = useTranslation('calls')
  const href = safeCallHref(call.url)
  return (
    <div
      className={cn(
        'mt-1 flex max-w-[34rem] items-center gap-3 rounded-lg border border-border bg-subtle py-2.5 pr-2.5 pl-3',
        compact && 'max-w-full',
      )}
    >
      {/* The narrow thread panel keeps its width for the title, on one line. */}
      {compact ? null : (
        <span className="grid size-9 shrink-0 place-items-center rounded-md bg-secondary-soft text-secondary-text">
          <Video aria-hidden className="size-4.5" />
        </span>
      )}
      <div className="min-w-0 flex-1 leading-snug">
        <p className="text-sm font-semibold text-pretty break-words text-fg">
          {t('message.started', { name })}
        </p>
        <p className="flex min-w-0 items-center gap-1.5 text-xs text-fg-subtle">
          <span className="truncate">{call.host}</span>
          {showTime ? (
            <>
              <span aria-hidden>·</span>
              <time
                dateTime={createdAt}
                title={fullMoment(createdAt, i18n.language)}
                className="shrink-0 tabular-nums"
              >
                {formatTime(createdAt, i18n.language)}
              </time>
            </>
          ) : null}
        </p>
        {href ? null : <p className="text-xs text-danger-text">{t('message.unsafe')}</p>}
      </div>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={t('message.joinLabel', { host: call.host })}
          className={cn(buttonVariants({ variant: 'primary', size: 'sm' }), 'shrink-0')}
        >
          {t('message.join')}
          <ArrowUpRight aria-hidden className="size-3.5" />
        </a>
      ) : null}
    </div>
  )
}
