import { Navigate, useLocation, useParams } from 'react-router'
import type { Params } from 'react-router'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths, settingsPaths } from '@/lib/paths'
import { movedPage, settingsPlace, withQuery } from './shell/registry'

/** `settings/projects`: the list of projects is "All projects" now. */
export function ToAllProjects() {
  const workspace = useCurrentWorkspace()
  return <Navigate to={paths.projects(workspace.slug)} replace />
}

/** The page at a `/settings` address, or where it is now; `fallback` for one never heard of. */
function current(address: string, fallback: string): string {
  return movedPage(address) ?? (settingsPlace(address) ? address : fallback)
}

/**
 * Where an address used before Settings was one place leads now. Each takes the parameters
 * of the old address and its query; the query is kept, so `?setup=1&next=…` still works.
 */
export function oldAddress(pathname: string, params: Params, query: string): string {
  const workspace = params.workspace ?? ''
  const account = /^\/account(?:\/([^/]+))?\/?$/.exec(pathname)
  if (account) {
    const profile = settingsPaths.you('profile')
    return withQuery(current(`/settings/you/${account[1] ?? 'profile'}`, profile), query)
  }
  if (pathname.startsWith('/admin')) {
    const users = settingsPaths.server('users')
    return withQuery(current(`/settings/server/${params.section ?? 'users'}`, users), query)
  }
  if (pathname.startsWith('/connect-agent')) {
    return settingsPaths.connectAgent(new URLSearchParams(query).get('workspace') ?? undefined)
  }
  if (params.project) return withQuery(settingsPaths.project(workspace, params.project), query)
  if (/\/people\/?$/.test(pathname))
    return withQuery(settingsPaths.workspace(workspace, 'people'), query)
  if (params.section === 'agents') return settingsPaths.connectAgent(workspace)
  const general = settingsPaths.workspace(workspace)
  if (!params.section) return withQuery(general, query)
  return withQuery(current(`/settings/w/${workspace}/${params.section}`, general), query)
}

/** Sends an address used before Settings was one place to its new place. */
export function ToSettings() {
  const { pathname, search } = useLocation()
  const params = useParams()
  return <Navigate to={oldAddress(pathname, params, search)} replace />
}
