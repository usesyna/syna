import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'

/** The outline of the app while the first answers arrive. */
export function BootSkeleton() {
  const { t } = useTranslation()
  return (
    <div
      aria-busy
      className="canvas-ambient grid h-dvh grid-cols-1 not-phone:grid-cols-[var(--rail-width)_minmax(0,1fr)] not-phone:not-narrow:grid-cols-[var(--sidebar-width)_minmax(0,1fr)] not-phone:gap-(--shell-gap) not-phone:p-(--shell-gap)"
    >
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="glass-chrome hidden content-start gap-4 rounded-lg px-4 pt-5 not-phone:grid">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="mt-4 w-3/4" />
        <Skeleton className="w-1/2" />
        <Skeleton className="w-2/3" />
      </div>
      <div className="paper not-phone:rounded-lg" />
    </div>
  )
}
