import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { Presence } from '../people'

/**
 * Online (filled pine), away (hollow pine), offline (hollow grey). The ring
 * matches the surface behind it, so the dot reads on avatars and on rows.
 */
export function PresenceDot({
  presence,
  className,
  label = false,
}: {
  presence: Presence
  className?: string
  /** Spoken, for a dot that is the only sign of presence. */
  label?: boolean
}) {
  const { t } = useTranslation('conversations')
  return (
    <span
      role={label ? 'img' : undefined}
      aria-label={label ? t(`presence.${presence}`) : undefined}
      aria-hidden={label ? undefined : true}
      title={label ? t(`presence.${presence}`) : undefined}
      className={cn(
        'inline-block size-2 shrink-0 rounded-full shadow-[0_0_0_2px_var(--dot-ring,var(--color-surface))]',
        presence === 'online' && 'bg-success',
        presence === 'away' && 'border-[1.5px] border-success bg-(--dot-ring,var(--color-surface))',
        presence === 'offline' &&
          'border-[1.5px] border-fg-disabled bg-(--dot-ring,var(--color-surface))',
        className,
      )}
    />
  )
}
