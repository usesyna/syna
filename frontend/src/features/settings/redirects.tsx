import { Navigate, useLocation, useParams } from 'react-router'
import type { Params } from 'react-router'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths, settingsPaths } from '@/lib/paths'
import type { AdminSection, WorkspaceSection, YouSection } from '@/lib/paths'
import { SERVER_SECTIONS, WORKSPACE_SECTIONS, YOU_SECTIONS } from './shell/registry'

/** `settings/projects`: the list of projects is "All projects" now. */
export function ToAllProjects() {
  const workspace = useCurrentWorkspace()
  return <Navigate to={paths.projects(workspace.slug)} replace />
}

/**
 * Where an address used before Settings was one place leads now. Each takes the parameters
 * of the old address and its query; the query is kept, so `?setup=1&next=…` still works.
 */
export function oldAddress(pathname: string, params: Params, query: string): string {
  const search = query.startsWith('?') ? query.slice(1) : query
  const withQuery = (path: string) => {
    if (!search) return path
    return `${path}${path.includes('?') ? '&' : '?'}${search}`
  }
  const workspace = params.workspace ?? ''
  if (pathname === '/account' || pathname === '/account/')
    return withQuery(settingsPaths.you('profile'))
  const account = /^\/account\/([^/]+)\/?$/.exec(pathname)
  if (account) {
    const section = account[1] as YouSection
    return withQuery(
      YOU_SECTIONS.includes(section) ? settingsPaths.you(section) : settingsPaths.you('profile'),
    )
  }
  if (pathname.startsWith('/admin')) {
    const section = (params.section ?? 'users') as AdminSection
    return withQuery(settingsPaths.server(SERVER_SECTIONS.includes(section) ? section : 'users'))
  }
  if (pathname.startsWith('/connect-agent')) {
    const named = new URLSearchParams(search).get('workspace') ?? undefined
    return settingsPaths.connectAgent(named)
  }
  if (params.project) return withQuery(settingsPaths.project(workspace, params.project))
  if (/\/people\/?$/.test(pathname)) return withQuery(settingsPaths.workspace(workspace, 'people'))
  const section = params.section
  if (section === 'agents') return settingsPaths.connectAgent(workspace)
  if (section && WORKSPACE_SECTIONS.includes(section as WorkspaceSection)) {
    return withQuery(settingsPaths.workspace(workspace, section as WorkspaceSection))
  }
  return withQuery(settingsPaths.workspace(workspace))
}

/** Sends an address used before Settings was one place to its new place. */
export function ToSettings() {
  const { pathname, search } = useLocation()
  const params = useParams()
  return <Navigate to={oldAddress(pathname, params, search)} replace />
}
