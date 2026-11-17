import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'

/** The outline of the app while the first answers arrive. */
export function BootSkeleton() {
  const { t } = useTranslation()
  return (
    <div
      aria-busy
      className="grid h-dvh grid-cols-1 bg-canvas lg:grid-cols-[var(--sidebar-width)_minmax(0,1fr)]"
    >
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="hidden gap-4 px-4 pt-5 lg:grid lg:content-start">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="mt-4 w-3/4" />
        <Skeleton className="w-1/2" />
        <Skeleton className="w-2/3" />
      </div>
      <div className="bg-surface lg:my-2 lg:mr-2 lg:rounded-lg lg:border lg:border-border-canvas" />
    </div>
  )
}
