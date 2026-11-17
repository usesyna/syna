import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { Page } from '@/components/Page'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { SettingsNav } from './SettingsNav'

interface SettingsPageProps {
  title: string
  lead?: ReactNode
  actions?: ReactNode
  /** Crumbs between "Settings" and the title, such as the Projects section. */
  crumbs?: string[]
  children?: ReactNode
}

/**
 * A page of the workspace settings: the section tabs, then the page itself. For a member who
 * manages nothing it is a plain page, as People is: two tabs would make a settings area of it.
 */
export function SettingsPage({ title, lead, actions, crumbs = [], children }: SettingsPageProps) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const plain = !isAdminRole(workspace.role)
  usePageTitle(...(plain ? [title] : [t('title'), ...crumbs, title]))
  if (plain) {
    return (
      <Page title={title} lead={lead} actions={actions}>
        {children}
      </Page>
    )
  }
  return (
    <>
      <SettingsNav workspace={workspace} />
      <Page title={title} lead={lead} actions={actions} className="pt-6 sm:pt-8">
        {children}
      </Page>
    </>
  )
}
