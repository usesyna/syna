import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'

/** Tells a public reader that the page may be outdated, never who asked, why or from what. */
export function PublicOutdated({
  needsRedo,
  possiblyStale,
  className,
}: {
  needsRedo?: boolean
  possiblyStale?: boolean
  className?: string
}) {
  const { t } = useTranslation('sharing')
  if (!needsRedo && !possiblyStale) return null
  return (
    <div
      role="status"
      className={cn('flex items-start gap-3 rounded-lg bg-warning-soft p-3 text-sm', className)}
    >
      <History aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-warning-text')} />
      <p className="min-w-0 text-fg-muted">
        <span className="font-medium text-fg">{t('public.outdated')}</span>{' '}
        {[
          needsRedo ? t('public.outdatedRedo') : null,
          possiblyStale ? t('public.outdatedStale') : null,
        ]
          .filter(Boolean)
          .join(' ')}
      </p>
    </div>
  )
}
