import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'

/** Placeholder lines while a list loads. */
export function ListLoading({ rows = 3, className }: { rows?: number; className?: string }) {
  const { t } = useTranslation()
  return (
    <div aria-busy className={cn('grid gap-4 py-3', className)}>
      <span className="sr-only">{t('ui.loading')}</span>
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} className={index % 2 ? 'w-1/2' : 'w-2/3'} />
      ))}
    </div>
  )
}
