import { Lock } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Outlet, useLocation } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { sectionOf, settingsSections } from './SettingsNav'

/** Workspace settings: only for owners and admins, and only the sections that apply. */
export function SettingsLayout() {
  const workspace = useCurrentWorkspace()
  const { pathname } = useLocation()
  if (!isAdminRole(workspace.role)) return <NotAllowed />
  const section = sectionOf(pathname)
  if (!section || !settingsSections(workspace).includes(section)) return <NotFoundPage />
  return <Outlet />
}

function NotAllowed() {
  const { t } = useTranslation('settings')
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
