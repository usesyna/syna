import type { ReactNode } from 'react'
import { Page } from '@/components/Page'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useSettingsFrame } from './shell/frame'

interface SettingsPageProps {
  title: string
  lead?: ReactNode
  actions?: ReactNode
  /** Crumbs between "Settings" and the title, such as the Projects section. */
  crumbs?: string[]
  children?: ReactNode
}

/**
 * A page of a workspace's settings. Inside Settings it carries where it lives above the
 * title, and who it applies to and who changes it under the lead; Settings names it in
 * the top bar. Outside Settings it is a plain page.
 */
export function SettingsPage({ title, lead, actions, crumbs = [], children }: SettingsPageProps) {
  const frame = useSettingsFrame()
  usePageTitle(...crumbs, title)
  return (
    <Page eyebrow={frame?.eyebrow} title={title} lead={lead} actions={actions} below={frame?.scope}>
      {children}
    </Page>
  )
}
