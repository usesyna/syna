import type { TFunction } from 'i18next'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import type { UserStatus } from './api'
import { describeUntil } from './time'

/** A status with words and no emoji still shows a mark next to the name. */
export const DEFAULT_STATUS_EMOJI = '\u{1F4AC}'

/** "until 16:30", "until tomorrow, 09:00", "for today", "until the end of Sunday". */
export function untilText(t: TFunction<'account'>, iso: string, locale: string): string {
  const until = describeUntil(new Date(iso), new Date(), locale)
  switch (until.kind) {
    case 'time':
      return t('until.time', { time: until.time })
    case 'endOfToday':
      return t('until.endOfToday')
    case 'tomorrow':
      return t('until.tomorrow', { time: until.time })
    case 'endOfDay':
      return t('until.endOfDay', { day: until.day })
    case 'date':
      return t('until.date', { date: until.date })
  }
}

/** The status as one line: what the person wrote, and until when. */
export function useStatusLine() {
  const { t, i18n } = useTranslation('account')
  return (status: UserStatus, { emoji = false }: { emoji?: boolean } = {}) => {
    const head = [emoji ? status.emoji || DEFAULT_STATUS_EMOJI : '', status.text]
      .filter(Boolean)
      .join(' ')
    const until = status.expires_at ? untilText(t, status.expires_at, i18n.language) : ''
    return [head, until].filter(Boolean).join(' · ')
  }
}

/**
 * The emoji of a status after a person's name, with the words and the end in a
 * tooltip. Rendered as the conversations render a standard emoji.
 */
export function StatusEmoji({ status, className }: { status: UserStatus; className?: string }) {
  const line = useStatusLine()
  const label = line(status) || status.emoji
  return (
    <Tooltip content={label}>
      <span
        role="img"
        aria-label={label}
        data-status-emoji=""
        className={cn('shrink-0 cursor-default text-[0.95em] leading-none', className)}
      >
        {status.emoji || DEFAULT_STATUS_EMOJI}
      </span>
    </Tooltip>
  )
}

/** A person's name followed by their status: the one way the app shows both. */
export function PersonName({
  name,
  status,
  className,
  nameClassName,
}: {
  name: ReactNode
  status: UserStatus | null | undefined
  className?: string
  nameClassName?: string
}) {
  return (
    <span className={cn('inline-flex min-w-0 items-center gap-1.5', className)}>
      <span className={cn('min-w-0 truncate', nameClassName)}>{name}</span>
      {status ? <StatusEmoji status={status} /> : null}
    </span>
  )
}
