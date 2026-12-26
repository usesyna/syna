import { ArrowLeft, Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'

/** The page of an import of Slack: only for the admins of the workspace. */
export function Frame({
  title,
  lead,
  children,
}: {
  title: string
  lead?: ReactNode
  children: (workspace: Workspace) => ReactNode
}) {
  const { t } = useTranslation('slackImport')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'))
  if (!isAdminRole(workspace.role)) {
    return (
      <div className="p-6 sm:p-10">
        <EmptyState
          icon={Lock}
          titleAs="h2"
          title={t('closed.title')}
          description={t('closed.body')}
        />
      </div>
    )
  }
  return (
    <Page
      title={title}
      lead={lead}
      eyebrow={
        <Link
          to={settingsPaths.workspace(workspace.slug, 'calls')}
          className="-ml-1.5 inline-flex h-6.5 items-center gap-1 rounded-sm px-1.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
        >
          <ArrowLeft aria-hidden className="size-3.5" />
          {t('back')}
        </Link>
      }
    >
      {children(workspace)}
    </Page>
  )
}
