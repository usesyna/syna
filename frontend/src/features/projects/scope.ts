import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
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

/**
 * Set by the project's layout: a tool whose read of the project's content is refused calls
 * it, and the project, its header, tabs and actions included, gives way to not found.
 */
export const ProjectRefusal = createContext<(() => void) | null>(null)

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

/**
 * A read refused under a layout, such as a tab of a skill: what the layout shows gives way
 * to not found at once, for this visit and after the next navigation too, until the
 * layout's own read succeeds again. That read starts with the refusal, and again on a
 * navigation while it has not succeeded.
 */
export function useRefusal(read: {
  dataUpdatedAt: number
  refetch: (options?: { cancelRefetch?: boolean }) => Promise<unknown>
}): { refused: boolean; refuse: () => void } {
  const { key: visit } = useLocation()
  const [refusal, setRefusal] = useState<{ visit: string; at: number } | null>(null)
  const { dataUpdatedAt: at, refetch } = read
  const refuse = useCallback(() => {
    setRefusal({ visit, at })
    void refetch({ cancelRefetch: false })
  }, [visit, at, refetch])
  const refused = refusal !== null && (refusal.visit === visit || at <= refusal.at)
  const waiting = refused && refusal.visit !== visit
  useEffect(() => {
    if (waiting) void refetch({ cancelRefetch: false })
  }, [waiting, visit, refetch])
  return { refused, refuse }
}
