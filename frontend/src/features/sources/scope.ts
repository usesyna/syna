import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { useMemo } from 'react'
import { isAdminRole, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { useProjectScope } from '@/features/projects/scope'
import type { Crumb } from '@/features/shell/TopBar'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useConnections, useRoutingCounts } from './api'
import type { Connection, InboxRoutingCounts } from './api'
import { creatableScopes, targetProjects } from './access'
import { healthKind } from './health'
import { sourcePaths } from './paths'

/** A source that stopped, or whose imports keep failing: someone has to look at it. */
export function isFailing(connection: Connection): boolean {
  const kind = healthKind(connection)
  return kind === 'stopped' || kind === 'failing'
}

/**
 * How many items of each source wait to be sorted in a workspace, in full, among those
 * the person could file: by connection.
 */
export function waitingIn(
  counts: InboxRoutingCounts | undefined,
  workspaceId: string,
): Map<string, number> {
  return new Map(
    (counts?.items ?? [])
      .filter((row) => row.workspace_id === workspaceId && row.count > 0)
      .map((row) => [row.connection_id, row.count]),
  )
}

/** How many items of each source wait to be sorted, in every workspace: by connection. */
export function waitingByConnection(counts: InboxRoutingCounts | undefined): Map<string, number> {
  const waiting = new Map<string, number>()
  for (const row of counts?.items ?? [])
    waiting.set(row.connection_id, (waiting.get(row.connection_id) ?? 0) + row.count)
  return waiting
}

/** What waits to be sorted in a workspace, for those who administer it. */
export function useWaitingIn(workspace: Pick<Workspace, 'id' | 'role'>): Map<string, number> {
  const counts = useRoutingCounts(isAdminRole(workspace.role)).data
  return useMemo(() => waitingIn(counts, workspace.id), [counts, workspace.id])
}

/**
 * The groups of the sources list: those of the whole instance (given to instance
 * admins alone), the shared ones and the person's own.
 */
export function connectionGroups<T extends Pick<Connection, 'scope'>>(connections: T[]) {
  const of = (scope: Connection['scope']) =>
    connections.filter((connection) => connection.scope === scope)
  return { instance: of('instance'), shared: of('shared'), personal: of('personal') }
}

/**
 * Where a connection opens: under the project it imports into, or, when that
 * project is not one the person can name, at the workspace address that shows it
 * as it is. A draft the person may finish opens its setup instead.
 */
export function connectionPath(
  workspace: string,
  connection: Pick<Connection, 'id' | 'project_id' | 'connector'>,
  projects: Pick<Project, 'id' | 'slug'>[],
  options: { draft?: boolean; tab?: string } = {},
): string {
  const project = projects.find((item) => item.id === connection.project_id)?.slug
  return options.draft
    ? sourcePaths.draft(workspace, connection.connector, connection.id, project)
    : sourcePaths.connection(workspace, connection.id, project, options.tab)
}

export interface SourcesTab {
  /** Whether the tab is shown: there is a source the person can see, or they may add one. */
  shown: boolean
  /** One of those sources is failing or stopped, or has items waiting to be sorted. */
  attention: boolean
  /** One of those sources is failing or stopped. */
  failing: boolean
  /** How many items of those sources wait here to be sorted. */
  sorting: number
  /** The person may add a source here. */
  canAdd: boolean
}

/**
 * The Sources tab of a project, or of "All projects" without one: shown to whoever
 * may see at least one of its sources or may add one there, and marked while one
 * of them needs attention: it fails, or items of it wait here to be sorted (on "All
 * projects", items of any source). What the person may see is what the API lists for
 * them; `waiting` counts what they could file, by connection (see `waitingIn`).
 */
export function sourcesTab(
  workspace: Pick<Workspace, 'role' | 'kind' | 'role_needed'>,
  connections: Connection[],
  projects: Pick<Project, 'id' | 'role'>[],
  project?: Pick<Project, 'id' | 'role'>,
  waiting: Map<string, number> = new Map(),
): SourcesTab {
  const own = project
    ? connections.filter((connection) => connection.project_id === project.id)
    : connections
  const canAdd =
    creatableScopes(workspace).length > 0 &&
    targetProjects(project ? [project] : projects).length > 0
  const sorting = project
    ? own.reduce((total, connection) => total + (waiting.get(connection.id) ?? 0), 0)
    : [...waiting.values()].reduce((total, count) => total + count, 0)
  const failing = own.some(isFailing)
  return {
    shown: own.length > 0 || canAdd || sorting > 0,
    attention: failing || sorting > 0,
    failing,
    sorting,
    canAdd,
  }
}

/** The Sources tab of `project`, or of "All projects", for the person signed in. */
export function useSourcesTab(
  workspace: Pick<Workspace, 'id' | 'role' | 'kind' | 'role_needed'>,
  project?: Pick<Project, 'id' | 'role'>,
): SourcesTab {
  const connections = useConnections(workspace.id).data ?? []
  const projects = useProjects(workspace.id).data ?? []
  const waiting = useWaitingIn(workspace)
  return sourcesTab(workspace, connections, projects, project, waiting)
}

/**
 * The project a sources page is about: the project whose tab it is, or the one
 * named in the address of a page of its own (a setup, a connection). Null on
 * "All projects", and while the projects load.
 */
export function useSourceProject(): Project | null {
  const scope = useProjectScope()
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  if (scope) return scope
  if (!slug) return null
  return projects.data?.find((project) => project.slug === slug) ?? null
}

/**
 * The project a source connected from here imports into to start with: the project of the
 * page, when the person may import into it; otherwise none, and the setup asks.
 */
export function useSourceTarget(): Project | null {
  const project = useSourceProject()
  return project && targetProjects([project]).length > 0 ? project : null
}

/**
 * The first crumbs of a sources page of its own: the project it is about (or
 * "All projects"), then its Sources tab, which is the way back.
 */
export function useSourcesCrumbs(project: Pick<Project, 'name' | 'slug'> | null = null): Crumb[] {
  const { t } = useTranslation('sources')
  const { t: tProjects } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const fromAddress = useSourceProject()
  const place = project ?? fromAddress
  return [
    place
      ? { label: place.name, href: paths.project(workspace.slug, place.slug) }
      : { label: tProjects('all.title'), href: paths.projects(workspace.slug) },
    { label: t('title'), href: sourcePaths.list(workspace.slug, place?.slug) },
  ]
}
