import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { Presence } from '../people'

/**
 * Online (filled pine), away (hollow pine), offline (hollow grey). The ring
 * matches the surface behind it, so the dot reads on avatars and on rows.
 * While the person paused their notifications the dot carries a small "z".
 */
export function PresenceDot({
  presence,
  paused = false,
  className,
  label = false,
}: {
  presence: Presence
  /** The person paused their notifications. */
  paused?: boolean
  className?: string
  /** Spoken, for a dot that is the only sign of presence. */
  label?: boolean
}) {
  const { t } = useTranslation('conversations')
  const spoken = [t(`presence.${presence}`), paused ? t('presence.notificationsPaused') : '']
    .filter(Boolean)
    .join(', ')
  return (
    <span
      role={label ? 'img' : undefined}
      aria-label={label ? spoken : undefined}
      aria-hidden={label ? undefined : true}
      title={label ? spoken : undefined}
      data-paused={paused ? '' : undefined}
      className={cn(
        'inline-block size-2 shrink-0 rounded-full shadow-[0_0_0_2px_var(--dot-ring,var(--color-surface))]',
        presence === 'online' && 'bg-success text-on-secondary',
        presence === 'away' &&
          'border-[1.5px] border-success bg-(--dot-ring,var(--color-surface)) text-success',
        presence === 'offline' &&
          'border-[1.5px] border-fg-disabled bg-(--dot-ring,var(--color-surface)) text-fg-subtle',
        className,
        paused && 'grid size-2.5 place-items-center text-[7px] leading-none font-bold',
      )}
    >
      {paused ? 'z' : null}
    </span>
  )
}
