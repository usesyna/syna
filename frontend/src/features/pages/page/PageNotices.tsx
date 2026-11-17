import { CircleAlert, Lock, LogIn, RefreshCw, Trash2 } from 'lucide-react'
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
  className = 'mt-6',
}: {
  tone: 'warning' | 'danger' | 'neutral'
  icon: ReactNode
  title: string
  children: ReactNode
  actions?: ReactNode
  className?: string
}) {
  return (
    <div
      role="alert"
      className={cn(
        'flex items-start gap-2.5 rounded-md border px-4 py-3 text-md leading-normal',
        className,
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
  className,
}: {
  unsent: boolean
  onReconnect: () => void
  className?: string
}) {
  const { t } = useTranslation('pages')
  const here = `${window.location.pathname}${window.location.search}`
  return (
    <Notice
      tone="warning"
      icon={<LogIn aria-hidden />}
      title={t('notice.signedOutTitle')}
      className={className}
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
export function NoAccessNotice({
  unsent,
  projectHref,
  title,
  className,
}: {
  unsent: boolean
  projectHref: string
  /** In place of the title that speaks of a page. */
  title?: string
  className?: string
}) {
  const { t } = useTranslation('pages')
  return (
    <Notice
      tone="danger"
      icon={<Lock aria-hidden />}
      title={title ?? t('notice.noAccessTitle')}
      className={className}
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

/** The server refused what was sent, too large or too fast: nothing more is saved until a reconnection. */
export function RefusedNotice({
  status,
  onReconnect,
  className,
}: {
  status: { kind: 'tooLarge'; reason?: string } | { kind: 'rateLimited' }
  onReconnect: () => void
  className?: string
}) {
  const { t } = useTranslation('pages')
  const wholeDocument = status.kind === 'tooLarge' && /^document/i.test(status.reason ?? '')
  return (
    <Notice
      tone="warning"
      icon={<CircleAlert aria-hidden />}
      title={
        status.kind === 'rateLimited'
          ? t('notice.rateLimitedTitle')
          : wholeDocument
            ? t('notice.documentTooLargeTitle')
            : t('notice.tooLargeTitle')
      }
      className={className}
      actions={
        <Button size="sm" onClick={onReconnect}>
          <RefreshCw aria-hidden className={iconSm} />
          {t('notice.reconnect')}
        </Button>
      }
    >
      {status.kind === 'rateLimited'
        ? t('notice.rateLimited')
        : wholeDocument
          ? t('notice.documentTooLarge')
          : t('notice.tooLarge')}
    </Notice>
  )
}

/** The page is in the trash: readable, not editable, and one click from coming back. */
export function TrashedNotice({
  canRestore,
  restoring,
  onRestore,
  purgeDate,
  title,
  className,
}: {
  canRestore: boolean
  restoring: boolean
  onRestore: () => void
  purgeDate: string
  /** In place of the title that speaks of a page. */
  title?: string
  className?: string
}) {
  const { t } = useTranslation('pages')
  return (
    <Notice
      tone="neutral"
      icon={<Trash2 aria-hidden />}
      title={title ?? t('notice.trashedTitle')}
      className={className}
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
