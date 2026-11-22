import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Mark } from '@/components/ui/Mark'
import { cn } from '@/lib/cn'

export function PublicFrame({
  nav,
  wide = false,
  children,
}: {
  nav?: ReactNode
  /** The page was set to full width by its editors. */
  wide?: boolean
  children: ReactNode
}) {
  return (
    <div
      className={cn(
        'mx-auto grid w-full gap-x-14 px-5 pt-10 sm:px-10 sm:pt-16',
        wide && 'max-w-full xl:px-24',
        nav
          ? [
              !wide && 'max-w-[calc(var(--measure)+16rem+var(--space-12)*2)]',
              wide
                ? 'lg:grid-cols-[13rem_minmax(0,1fr)]'
                : 'lg:grid-cols-[13rem_minmax(0,var(--measure))]',
            ]
          : !wide && 'max-w-[calc(var(--measure)+var(--space-12)*2)]',
      )}
    >
      {nav}
      <main className="min-w-0">{children}</main>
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
