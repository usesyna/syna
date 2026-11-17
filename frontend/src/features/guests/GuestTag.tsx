import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

/** A small quiet word after the name of a guest, wherever one appears. */
export function GuestTag({ className }: { className?: string }) {
  const { t } = useTranslation('guests')
  return (
    <span
      title={t('tagHelp')}
      className={cn(
        'shrink-0 rounded-xs bg-info-soft px-1 py-px text-2xs leading-4 font-medium text-info-text',
        className,
      )}
    >
      {t('tag')}
    </span>
  )
}
