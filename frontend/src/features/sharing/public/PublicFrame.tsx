import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Mark } from '@/components/ui/Mark'
import { cn } from '@/lib/cn'

export function PublicFrame({
  nav,
  wide = false,
  inApp = false,
  children,
}: {
  nav?: ReactNode
  /** The page was set to full width by its editors. */
  wide?: boolean
  /** Inside the app: its sidebar is already on the left, and its frame is the main region. */
  inApp?: boolean
  children: ReactNode
}) {
  const content = cn(
    'mx-auto w-full min-w-0 px-5 pt-10 sm:px-10 sm:pt-16',
    wide ? 'max-w-full xl:px-24' : 'max-w-[calc(var(--measure)+var(--space-12)*2)]',
  )
  if (inApp) {
    return (
      <div className={cn(content, 'pt-6 sm:pt-8')}>
        {nav}
        {children}
      </div>
    )
  }
  if (!nav) return <main className={content}>{children}</main>
  // With pages to move between, the tree sits on the left edge like the app's sidebar.
  return (
    <div className="w-full lg:grid lg:grid-cols-[16rem_minmax(0,1fr)]">
      <aside className="px-5 pt-6 sm:px-10 lg:sticky lg:top-0 lg:h-dvh lg:overflow-y-auto lg:border-r lg:border-border lg:px-3 lg:py-6">
        {nav}
      </aside>
      <main className={content}>{children}</main>
    </div>
  )
}

export function PublicFooter({ wide }: { wide?: boolean }) {
  const { t } = useTranslation('sharing')
  return (
    <footer className="mt-auto pt-16 pb-8">
      <p
        className={cn(
          'mx-auto flex w-full items-center gap-1.5 px-5 text-xs text-fg-subtle sm:px-10',
          wide ? 'max-w-full xl:px-24' : 'max-w-[calc(var(--measure)+var(--space-12)*2)]',
        )}
      >
        <Mark size={14} />
        {t('public.publishedWith')}
      </p>
    </footer>
  )
}
