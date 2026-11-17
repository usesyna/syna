import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'
import { Page } from '@/components/Page'
import { navTabClasses } from '@/components/ui/Tabs'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { healthPaths } from './paths'

/** The two halves of knowledge health, as tabs: pages gone stale, and questions with no answer. */
export function HealthNav() {
  const { t } = useTranslation('health')
  const workspace = useCurrentWorkspace()
  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-4 sm:px-10 sm:pt-6">
      <nav
        aria-label={t('nav.label')}
        className="flex gap-5 overflow-x-auto border-b border-border"
      >
        <NavLink to={healthPaths.pages(workspace.slug)} end className={navTabClasses}>
          {t('nav.pages')}
        </NavLink>
        <NavLink to={healthPaths.unanswered(workspace.slug)} end className={navTabClasses}>
          {t('nav.questions')}
        </NavLink>
      </nav>
    </div>
  )
}

interface HealthFrameProps {
  title: string
  lead?: ReactNode
  children?: ReactNode
}

/** A screen of knowledge health: the tabs, then the page itself. */
export function HealthFrame({ title, lead, children }: HealthFrameProps) {
  const { t } = useTranslation('health')
  return (
    <>
      <HealthNav />
      <Page eyebrow={<span>{t('title')}</span>} title={title} lead={lead} className="pt-6 sm:pt-8">
        {children}
      </Page>
    </>
  )
}
