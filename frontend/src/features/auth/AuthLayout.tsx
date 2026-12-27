import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ThemeToggle } from '@/components/ThemeToggle'
import { MarkTile } from '@/components/ui/Mark'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'

interface AuthLayoutProps {
  title: ReactNode
  /** Sets the browser tab title. */
  documentTitle: string
  lead?: ReactNode
  children: ReactNode
  /** Under the card: a way out, such as "No account?". */
  footer?: ReactNode
  wide?: boolean
}

/** The frame of the screens before the app: setup, sign in, invitations. */
export function AuthLayout({
  title,
  documentTitle,
  lead,
  children,
  footer,
  wide,
}: AuthLayoutProps) {
  const { t } = useTranslation()
  useEffect(() => {
    document.title = `${documentTitle} · ${t('app.name')}`
  }, [documentTitle, t])

  return (
    <div className="canvas-ambient flex min-h-dvh flex-col">
      <header className="flex items-center gap-2 px-5 pt-[max(1.25rem,calc(env(safe-area-inset-top)+0.5rem))] sm:px-8">
        <MarkTile />
        <span className="font-display text-lg font-semibold tracking-heading">{t('app.name')}</span>
      </header>
      <main className="flex flex-1 items-start justify-center px-4 pt-8 pb-12 sm:items-center sm:pt-4">
        <div className={cn('w-full', wide ? 'max-w-120' : 'max-w-100')}>
          <div className="paper rounded-xl px-5 py-6 sm:px-8 sm:py-8">
            <h1 className="font-display text-2xl leading-snug font-semibold tracking-heading text-balance">
              {title}
            </h1>
            {lead ? <div className="mt-1.5 text-fg-muted">{lead}</div> : null}
            <div className="mt-6">{children}</div>
          </div>
          {footer ? <div className="mt-4 px-1 text-sm text-fg-muted">{footer}</div> : null}
        </div>
      </main>
      <footer className="flex justify-center gap-2 px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
        <ThemeToggle />
        <LanguageSwitch />
      </footer>
    </div>
  )
}

/** The auth frame while its first answers arrive. */
export function AuthLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="canvas-ambient flex min-h-dvh items-center justify-center px-4">
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="paper grid w-full max-w-100 gap-4 rounded-xl px-8 py-8">
        <Skeleton className="h-5 w-1/2" />
        <Skeleton className="w-3/4" />
        <Skeleton className="mt-4 h-8" />
        <Skeleton className="h-8" />
      </div>
    </div>
  )
}
