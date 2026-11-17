import { Lock } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Navigate, Outlet, useLocation } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { sectionOf, sectionPath, useSettingsSections } from './SettingsNav'

/**
 * Workspace settings: every section for owners and admins, the ones that concern
 * everybody (people, connecting an agent) for the other members, nothing for a guest.
 */
export function SettingsLayout() {
  const workspace = useCurrentWorkspace()
  const { pathname } = useLocation()
  const sections = useSettingsSections(workspace)
  const section = sectionOf(pathname)
  if (!section) return <NotFoundPage />
  if (sections.includes(section)) return <Outlet />
  // A member opening the settings lands on the first section they may use.
  if (section === 'general' && sections[0]) {
    return <Navigate to={sectionPath(workspace.slug, sections[0])} replace />
  }
  if (!isAdminRole(workspace.role)) return <NotAllowed />
  return <NotFoundPage />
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
