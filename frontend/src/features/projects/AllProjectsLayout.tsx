import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet, useMatch } from 'react-router'
import { useProjects } from '@/api/hooks'
import { ShellPageContext, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useSourcesTab } from '@/features/sources/scope'
import { formatNumber } from '@/lib/format'
import { ScopeFrame } from './ScopeFrame'
import { workspaceTabs } from './tabs'

/**
 * "All projects": the same tabs as a project, above the workspace-wide tools at
 * their own addresses (`review`, `memories`, `automations`, `sources`, `health`, `graph`)
 * and the pages they lead to, such as a rule or the trash.
 */
export function AllProjectsLayout() {
  const all = useContext(ShellPageContext)?.allWorkspaces
  const onDirectory = useMatch('/w/:workspace/projects')
  return all && onDirectory ? <Outlet /> : <WorkspaceToolsLayout />
}

function WorkspaceToolsLayout() {
  const { t, i18n } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const onGraph = Boolean(useMatch('/w/:workspace/graph'))
  const count = projects.data?.length
  const sources = useSourcesTab(workspace)

  return (
    <ScopeFrame
      title={t('all.title')}
      meta={
        count === undefined ? null : (
          <span>{t('all.count', { count, formatted: formatNumber(count, i18n.language) })}</span>
        )
      }
      tabs={workspaceTabs(workspace, projects.data ?? [], sources.shown)}
      sourcesAttention={sources.attention}
      sourcesSorting={sources.sorting}
      fill={onGraph}
    >
      <Outlet />
    </ScopeFrame>
  )
}
