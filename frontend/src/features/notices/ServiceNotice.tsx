import { X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useInstance, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import { useModels } from '@/features/settings/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { hide, isHidden, isMissing } from './services'
import type { NoticeContext, Service } from './services'

/** What the screen needs and the instance may lack, and where it says so. */
export type NoticeKind = 'model.ask' | 'model.living' | 'email.invite' | 'email.notifications'

interface ServiceNoticeProps {
  kind: NoticeKind
  workspace: Workspace
  className?: string
}

/**
 * One calm sentence for a screen that needs something this instance lacks, drawn before anyone
 * fails on it. It names what still works and, for someone who can fix it, where to do that.
 * Nothing appears while the instance has not said, or once the service is set up.
 */
export function ServiceNotice({ kind, workspace, className }: ServiceNoticeProps) {
  const { t } = useTranslation('notices')
  const [service, context] = kind.split('.') as [Service, NoticeContext]
  const userId = useMe().data?.user.id ?? ''
  const instance = useInstance()
  const admin = isAdminRole(workspace.role)
  // A workspace may bring its own key: its admins see what their workspace has.
  const models = useModels(workspace.id, service === 'model' && admin)
  // Only an admin now: a disabled query still holds what an admin read before.
  const chat = admin ? models.data?.find((slot) => slot.slot === 'chat') : undefined
  const missing =
    service === 'model' && chat ? !chat.configured : isMissing(service, instance.data?.services)
  const [hidden, setHidden] = useState(() => isHidden(userId, service, context))

  if (!missing || hidden || !userId) return null

  // Models have a screen for admins; email lives in the configuration of the server.
  const fix =
    service === 'model' && admin
      ? { href: paths.settings(workspace.slug, 'models', 'ws.modelAnswers'), label: t('model.fix') }
      : null

  return (
    <aside
      role="note"
      className={cn(
        'flex items-start gap-3 rounded-md border border-border bg-subtle py-2.5 pr-2 pl-3.5 text-sm',
        className,
      )}
    >
      <div className="min-w-0 flex-1 leading-normal text-fg-muted">
        <p>{t(kind)}</p>
        <p className="mt-1">
          {fix ? (
            <Link
              to={fix.href}
              className="font-medium text-secondary-text underline underline-offset-2"
            >
              {fix.label}
            </Link>
          ) : (
            t(`${service}.${admin ? 'fixAdmin' : 'fixOther'}`)
          )}
        </p>
      </div>
      <IconButton
        size="xs"
        label={t('hide')}
        icon={<X aria-hidden />}
        onClick={() => {
          hide(userId, service, context)
          setHidden(true)
        }}
      />
    </aside>
  )
}
