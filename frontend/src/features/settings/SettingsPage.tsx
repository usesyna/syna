import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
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

/** A page of the workspace settings: the section tabs, then the page itself. */
export function SettingsPage({ title, lead, actions, crumbs = [], children }: SettingsPageProps) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'), ...crumbs, title)
  return (
    <>
      <SettingsNav workspace={workspace} />
      <Page
        eyebrow={<span>{t('title')}</span>}
        title={title}
        lead={lead}
        actions={actions}
        className="pt-6 sm:pt-8"
      >
        {children}
      </Page>
    </>
  )
}
