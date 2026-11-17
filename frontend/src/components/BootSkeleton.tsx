import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'

/** The outline of the app while the first answers arrive. */
export function BootSkeleton() {
  const { t } = useTranslation()
  return (
    <div
      aria-busy
      className="canvas-ambient grid h-dvh grid-cols-1 min-[761px]:grid-cols-[var(--sidebar-width)_minmax(0,1fr)] min-[761px]:gap-(--shell-gap) min-[761px]:p-(--shell-gap)"
    >
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="glass-chrome hidden content-start gap-4 rounded-lg px-4 pt-5 min-[761px]:grid">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="mt-4 w-3/4" />
        <Skeleton className="w-1/2" />
        <Skeleton className="w-2/3" />
      </div>
      <div className="paper min-[761px]:rounded-lg" />
    </div>
  )
}
