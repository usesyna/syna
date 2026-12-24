import type { Project, Workspace } from '@/api/hooks'
import { isAdminRole } from '@/api/hooks'
import { canEdit, canEditIn } from '@/features/pages/roles'
import { paths } from '@/lib/paths'

/** The tabs of a project's page and of "All projects", in the order they are shown. */
export type ScopeTab =
  | 'home'
  | 'overview'
  | 'review'
  | 'memories'
  | 'files'
  | 'skills'
  | 'automations'
  | 'sources'
  | 'health'
  | 'graph'
  | 'site'
  | 'settings'

type WorkspaceRole = Pick<Workspace, 'kind' | 'role'>
type ProjectRole = Pick<Project, 'role'>

/**
 * The tabs of a project's page this person may use, following the rule each tool
 * page already has: the review inbox, automations and health for the people who
 * edit the project, its settings for the people who manage it, memories, files and the graph for everyone. Sources
 * when `sources` says so: for whoever sees one of the project's sources or may
 * add one (see `sourcesTab`). Skills when `skills` says so: in a shared workspace,
 * where an admin can approve them.
 */
export function projectTabs(
  project: ProjectRole,
  sources = false,
  site = false,
  skills = false,
): ScopeTab[] {
  const writer = canEditIn(project)
  return [
    'overview',
    ...(writer ? (['review'] as const) : []),
    'memories',
    'files',
    ...(skills ? (['skills'] as const) : []),
    ...(writer ? (['automations'] as const) : []),
    ...(sources ? (['sources'] as const) : []),
    ...(writer ? (['health'] as const) : []),
    'graph',
    ...(site ? (['site'] as const) : []),
    ...(isAdminRole(project.role) ? (['settings'] as const) : []),
  ]
}

/**
 * The tabs of "All projects": the same tools across the workspace. The review
 * inbox for whoever edits some project; automations for whoever may write a rule
 * somewhere (an admin for the whole workspace, an editor in a project); sources
 * when `sources` says so; health for the workspace's editors.
 */
export function workspaceTabs(
  workspace: WorkspaceRole,
  projects: ProjectRole[],
  sources = false,
): ScopeTab[] {
  const writer = projects.some(canEditIn)
  return [
    'overview',
    ...(writer ? (['review'] as const) : []),
    'memories',
    ...(writer || isAdminRole(workspace.role) ? (['automations'] as const) : []),
    ...(sources ? (['sources'] as const) : []),
    ...(canEdit(workspace.role) ? (['health'] as const) : []),
    'graph',
  ]
}

const mainTabs: ScopeTab[] = ['home', 'overview', 'files', 'automations', 'sources']

/**
 * The tabs of a project in view, and those under "More": the inbox comes forward while
 * something waits in it, and the open tool is always in view.
 */
export function splitTabs(
  tabs: ScopeTab[],
  { waiting, current }: { waiting: boolean; current?: ScopeTab },
): { shown: ScopeTab[]; more: ScopeTab[] } {
  const inView = (tab: ScopeTab) =>
    mainTabs.includes(tab) || tab === current || (tab === 'review' && waiting)
  return { shown: tabs.filter(inView), more: tabs.filter((tab) => !inView(tab)) }
}

/**
 * Where a tab lives: under the project, or at the workspace-wide address of the tool. The
 * overview of a project that opens on a page of its own (`home`) has its own address.
 */
export function tabPath(workspace: string, tab: ScopeTab, project?: string, home = false): string {
  if (project) {
    if (tab === 'home') return paths.project(workspace, project)
    if (tab === 'overview' && home) return paths.projectOverview(workspace, project)
    if (tab === 'settings') return paths.projectSettings(workspace, project)
    return tab === 'overview'
      ? paths.project(workspace, project)
      : paths.projectTab(workspace, project, tab)
  }
  if (tab === 'overview') return paths.projects(workspace)
  if (tab === 'settings') return paths.settings(workspace)
  return `${paths.workspace(workspace)}/${tab}`
}
