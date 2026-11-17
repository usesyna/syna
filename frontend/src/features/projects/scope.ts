import { createContext, useContext } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import type { Crumb } from '@/features/shell/TopBar'
import { paths } from '@/lib/paths'

/**
 * The project a knowledge tool is shown for. The review inbox, the memories, the
 * automations, health and the graph are one page each: under "All projects" the
 * scope is null and they span the workspace; on a project's page they are fixed
 * to that project, without a project filter of their own.
 */
export const ProjectScopeContext = createContext<Project | null>(null)

/** The project the current tool is fixed to, or null for the whole workspace. */
export function useProjectScope(): Project | null {
  return useContext(ProjectScopeContext)
}

/** Names a tool page in the top bar after the place it belongs to: a project, or all of them. */
export function useScopedTitle(...crumbs: (string | Crumb)[]): void {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()
  const lead: Crumb = project
    ? { label: project.name, href: paths.project(workspace.slug, project.slug) }
    : { label: t('all.title'), href: paths.projects(workspace.slug) }
  usePageTitle(lead, ...crumbs)
}
