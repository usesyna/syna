import { ArrowLeft, Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { importPaths } from '@/features/imports/paths'
import { canEditIn } from '@/features/pages/roles'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { useCameFrom } from './paths'

/** The page of an import of Confluence or Jira: only for the admins of the workspace. */
export function Frame({
  title,
  lead,
  children,
}: {
  title: string
  lead?: ReactNode
  children: (workspace: Workspace) => ReactNode
}) {
  const { t } = useTranslation('atlassianImport')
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
    <Page title={title} lead={lead} eyebrow={<WayBack workspace={workspace} />}>
      {children(workspace)}
    </Page>
  )
}

/** To the import of documents, in the project the person came from; to the settings, which
 * lead here too, when there is no project they may import into. */
function WayBack({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  const from = useCameFrom()
  const projects = useProjects(workspace.id)
  if (projects.isPending) return null
  const open = (projects.data ?? []).filter(canEditIn)
  const project =
    open.find(({ slug }) => slug === from) ?? open.find((one) => one.is_default) ?? open[0]
  return (
    <Link
      to={
        project
          ? importPaths.start(workspace.slug, project.slug)
          : settingsPaths.workspace(workspace.slug, 'calls', 'ws.atlassian')
      }
      className="-ml-1.5 inline-flex h-6.5 items-center gap-1 rounded-sm px-1.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
    >
      <ArrowLeft aria-hidden className="size-3.5" />
      {t(project ? 'back' : 'backToSettings')}
    </Link>
  )
}
