import { Lock, LogIn, RefreshCw, Trash2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { paths } from '@/lib/paths'
import { cn } from '@/lib/cn'

function Notice({
  tone,
  icon,
  title,
  children,
  actions,
}: {
  tone: 'warning' | 'danger' | 'neutral'
  icon: ReactNode
  title: string
  children: ReactNode
  actions?: ReactNode
}) {
  return (
    <div
      role="alert"
      className={cn(
        'mt-6 flex items-start gap-2.5 rounded-md border px-4 py-3 text-md leading-normal',
        tone === 'warning' && 'border-transparent bg-warning-soft',
        tone === 'danger' && 'border-transparent bg-danger-soft',
        tone === 'neutral' && 'border-border bg-subtle',
      )}
    >
      <span
        className={cn(
          'mt-[0.2em] flex',
          tone === 'warning' && 'text-warning-text',
          tone === 'danger' && 'text-danger-text',
          tone === 'neutral' && 'text-fg-subtle',
        )}
      >
        {icon}
      </span>
      <div className="grid min-w-0 flex-1 gap-1">
        <p className="font-semibold text-fg">{title}</p>
        <p className="text-fg-muted">{children}</p>
        {actions ? <div className="mt-2 flex flex-wrap gap-2">{actions}</div> : null}
      </div>
    </div>
  )
}

/** The session ended while editing: nothing is lost, and this says how to go on. */
export function SignedOutNotice({
  unsent,
  onReconnect,
}: {
  unsent: boolean
  onReconnect: () => void
}) {
  const { t } = useTranslation('pages')
  const here = `${window.location.pathname}${window.location.search}`
  return (
    <Notice
      tone="warning"
      icon={<LogIn aria-hidden />}
      title={t('notice.signedOutTitle')}
      actions={
        <>
          <Button asChild variant="primary" size="sm">
            <a href={paths.login(here)} target="_blank" rel="noreferrer">
              {t('notice.signIn')}
            </a>
          </Button>
          <Button size="sm" onClick={onReconnect}>
            <RefreshCw aria-hidden className={iconSm} />
            {t('notice.reconnect')}
          </Button>
        </>
      }
    >
      {unsent ? t('notice.signedOutUnsent') : t('notice.signedOut')}
    </Notice>
  )
}

/** Access to the page was lost while it was open. */
export function NoAccessNotice({ unsent, projectHref }: { unsent: boolean; projectHref: string }) {
  const { t } = useTranslation('pages')
  return (
    <Notice
      tone="danger"
      icon={<Lock aria-hidden />}
      title={t('notice.noAccessTitle')}
      actions={
        <Button asChild size="sm">
          <Link to={projectHref}>{t('notice.backToProject')}</Link>
        </Button>
      }
    >
      {unsent ? t('notice.noAccessUnsent') : t('notice.noAccess')}
    </Notice>
  )
}

/** The page is in the trash: readable, not editable, and one click from coming back. */
export function TrashedNotice({
  canRestore,
  restoring,
  onRestore,
  purgeDate,
}: {
  canRestore: boolean
  restoring: boolean
  onRestore: () => void
  purgeDate: string
}) {
  const { t } = useTranslation('pages')
  return (
    <Notice
      tone="neutral"
      icon={<Trash2 aria-hidden />}
      title={t('notice.trashedTitle')}
      actions={
        canRestore ? (
          <Button variant="primary" size="sm" loading={restoring} onClick={onRestore}>
            {t('notice.restore')}
          </Button>
        ) : undefined
      }
    >
      {t('notice.trashed', { date: purgeDate })}
    </Notice>
  )
}
