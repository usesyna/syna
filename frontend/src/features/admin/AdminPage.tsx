import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet } from 'react-router'
import { useMe } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { useSettingsFrame } from '@/features/settings/shell/frame'
import { usePageTitle } from '@/features/shell/WorkspaceContext'

/** Instance administration: only for instance admins. */
export function AdminLayout() {
  const me = useMe().data
  if (!me?.user.is_instance_admin) return <NotAllowed />
  return <Outlet />
}

function NotAllowed() {
  const { t } = useTranslation('admin')
  usePageTitle(t('title'))
  return (
    <Page title={t('title')}>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('forbidden.title')}
        description={t('forbidden.body')}
      />
    </Page>
  )
}

interface AdminPageProps {
  title: string
  lead?: ReactNode
  actions?: ReactNode
  children?: ReactNode
}

/**
 * A page of the server's settings: where it lives, who it applies to, and what the role does
 * not give. The navigation of Settings leads between them.
 */
export function AdminPage({ title, lead, actions, children }: AdminPageProps) {
  const { t } = useTranslation('admin')
  const frame = useSettingsFrame()
  usePageTitle(t('title'), title)
  return (
    <Page
      eyebrow={frame?.eyebrow ?? <span>{t('title')}</span>}
      title={title}
      lead={lead}
      actions={actions}
      below={frame?.scope}
    >
      <p className="mb-8 flex items-start gap-2 rounded-md border border-border bg-subtle px-3 py-2.5 text-sm text-fg-muted">
        <Lock aria-hidden className="mt-0.5 text-fg-subtle" />
        {t('noContent')}
      </p>
      {children}
    </Page>
  )
}
