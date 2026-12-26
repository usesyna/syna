import { lazy } from 'react'
import type { ComponentType } from 'react'
import type { PageId } from '../lines/registry'

/** The component of each page. The search draws the same ones, with only the lines it found. */
export const PAGES: Record<PageId, ComponentType> = {
  'you.profile': lazy(() => import('./ProfilePage')),
  'you.notifications': lazy(() => import('./NotificationsPage')),
  'you.security': lazy(() => import('./SecurityPage')),
  'you.tokens': lazy(() => import('./AppsPage')),
  'you.servers': lazy(() => import('./ServersPage')),
  'ws.general': lazy(() => import('./GeneralPage')),
  'ws.people': lazy(() => import('./PeoplePage')),
  'ws.allowed': lazy(() => import('./AllowedPage')),
  'ws.models': lazy(() => import('./AiPage')),
  'ws.agents': lazy(() => import('./WorkspaceAgentsPage')),
  'ws.calls': lazy(() => import('./ChatPage')),
  'ws.sharing': lazy(() => import('./SharingPage')),
  'ws.activity': lazy(() => import('./ActivityPage')),
  'server.users': lazy(() => import('./AccountsPage')),
  'server.agents': lazy(() => import('./ServerAgentsPage')),
  'server.appearance': lazy(() => import('./ServerAppearancePage')),
  'server.sources': lazy(() => import('./ServerSourcesPage')),
  'server.links': lazy(() => import('./ServerLinksPage')),
  'server.status': lazy(() => import('./ServerStatusPage')),
  'project.project': lazy(() => import('./ProjectPage')),
}
