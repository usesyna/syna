/** URL builders, so links between features agree on the structure. */
export const paths = {
  root: '/',
  setup: '/setup',
  login: (next?: string) => (next ? `/login?next=${encodeURIComponent(next)}` : '/login'),
  invite: (token: string) => `/invite/${encodeURIComponent(token)}`,
  workspace: (workspace: string) => `/w/${workspace}`,
  tasks: (workspace: string) => `/w/${workspace}/tasks`,
  inbox: (workspace: string) => `/w/${workspace}/inbox`,
  /** Ask, narrowed to a project when one is given. */
  ask: (workspace: string, project?: string) =>
    `/w/${workspace}/ask${project ? `?project=${encodeURIComponent(project)}` : ''}`,
  memories: (workspace: string) => `/w/${workspace}/memories`,
  memory: (workspace: string, itemId: string) => `/w/${workspace}/memories/${itemId}`,
  memoryTrash: (workspace: string) => `/w/${workspace}/memories/trash`,
  review: (workspace: string) => `/w/${workspace}/review`,
  search: (workspace: string, query?: string) =>
    query ? `/w/${workspace}/search?q=${encodeURIComponent(query)}` : `/w/${workspace}/search`,
  /** The Sources tab of "All projects"; a project's own is `projectTab(…, 'sources')`. */
  sources: (workspace: string) => `/w/${workspace}/sources`,
  /** The people of a workspace, in its settings. */
  people: (workspace: string) => settingsPaths.workspace(workspace, 'people'),
  conversations: (workspace: string, view?: 'threads' | 'saved' | 'unread' | 'scheduled') =>
    view ? `/w/${workspace}/c/${view}` : `/w/${workspace}/c`,
  allMessages: () => '/messages',
  messageThread: (
    conversationId: string,
    options?: { split?: boolean; message?: string; reply?: string },
  ) => {
    const query = new URLSearchParams()
    if (options?.split) query.set('list', '1')
    if (options?.message) query.set('message', options.message)
    if (options?.reply) query.set('thread', options.reply)
    return `/messages/${conversationId}${query.size ? `?${query}` : ''}`
  },
  /** A conversation; with a message, opened at that message and highlighted. */
  conversation: (_workspace: string, conversationId: string, messageId?: string): string =>
    paths.messageThread(conversationId, { message: messageId }),
  /** The notification centre as a page: what a phone opens. */
  notifications: (workspace: string) => `/w/${workspace}/notifications`,
  /** "All projects": the projects the person can reach, above the workspace-wide tools. */
  projects: (workspace: string) => `/w/${workspace}/projects`,
  project: (workspace: string, project: string) => `/w/${workspace}/p/${project}`,
  /** The overview of a project that opens on a page of its own. */
  projectOverview: (workspace: string, project: string) => `/w/${workspace}/p/${project}/overview`,
  /** A tab of a project's page: its review inbox, memories, files, skills, automations, sources, health, graph or settings. */
  projectTab: (workspace: string, project: string, tab: ProjectTab) =>
    `/w/${workspace}/p/${project}/${tab}`,
  /** A file of a project, opened in its Files tab: what "Copy link" copies. */
  projectFile: (workspace: string, project: string, fileId: string) =>
    `/w/${workspace}/p/${project}/files/${fileId}`,
  /** A page of a workspace's settings; its general settings without a section. */
  settings: (workspace: string, section?: SettingsSection) =>
    settingsPaths.workspace(workspace, section ?? 'general'),
  projectSettings: (workspace: string, project: string) =>
    settingsPaths.project(workspace, project),
  account: '/settings/you/profile',
  security: '/settings/you/security',
  /** Two-step enrolment, returning to `next` once the recovery codes are saved. */
  enrolTwoStep: (next?: string) =>
    `/settings/you/security?setup=1${next ? `&next=${encodeURIComponent(next)}` : ''}`,
  tokens: '/settings/you/tokens',
  /** Guided setup of an agent, starting from `workspace` (else from the workspace used last). */
  connectAgent: (workspace?: string) => settingsPaths.connectAgent(workspace),
  notificationSettings: '/settings/you/notifications',
  /** The page the one-click link of a notification e-mail opens. */
  emailUnsubscribe: (token: string) => `/email/unsubscribe?token=${encodeURIComponent(token)}`,
  /** A page of the server's settings, for instance admins: its accounts without a section. */
  admin: (section?: AdminSection) => settingsPaths.server(section ?? 'users'),
}

export type SettingsSection =
  | 'people'
  | 'access'
  | 'levels'
  | 'models'
  | 'activity'
  | 'sharing'
  | 'data'
  | 'calls'
  | 'emoji'
  | 'groups'
  | 'bots'
export type ProjectTab =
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
export type AdminSection =
  | 'users'
  | 'sign-in'
  | 'appearance'
  | 'ask'
  | 'agents'
  | 'sources'
  | 'status'
  | 'usage'
  | 'activity'
  | 'feedback'
  | 'workspaces'

/** The sections of Settings that apply only to the person, in every workspace. */
export type YouSection =
  'profile' | 'appearance' | 'notifications' | 'security' | 'tokens' | 'capture'
/** The sections of a workspace's settings, its general settings first. */
export type WorkspaceSection = 'general' | 'pages' | SettingsSection

/**
 * Settings, one place grouped by who a setting applies to: the person (`you`), the people
 * of a workspace (`w/<workspace>`), whoever opens a project (`w/<workspace>/p/<project>`)
 * and the whole server (`server`).
 */
export const settingsPaths = {
  root: '/settings',
  you: (section: YouSection) => `/settings/you/${section}`,
  /** The guided setup of an agent, under the person's tokens; `workspace` is where it starts. */
  connectAgent: (workspace?: string) =>
    `/settings/you/tokens/connect${workspace ? `?workspace=${encodeURIComponent(workspace)}` : ''}`,
  /** Every workspace of the person, to pick one (a phone's full-screen list). */
  spaces: '/settings/w',
  trash: '/settings/trash',
  deleteWorkspace: (workspace: string) => `/settings/w/${workspace}/general/delete`,
  workspace: (workspace: string, section: WorkspaceSection = 'general') =>
    `/settings/w/${workspace}/${section}`,
  /** Every project of a workspace whose settings the person may open. */
  projects: (workspace: string) => `/settings/w/${workspace}/projects`,
  project: (workspace: string, project: string) => `/settings/w/${workspace}/p/${project}`,
  server: (section: AdminSection = 'users') => `/settings/server/${section}`,
}

/**
 * The page to return to after signing in. Only paths of this app are accepted,
 * so a crafted link cannot send someone to another site.
 */
export function safeNext(value: string | null | undefined): string | null {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) {
    return null
  }
  return value
}

/**
 * An address a source gave, as a link: only an absolute web address (http or https) is
 * opened, so a crafted one cannot run script or reach another scheme. Null otherwise,
 * and it is shown as text.
 */
export function webHref(value: string | null | undefined): string | null {
  if (!value) return null
  const url = URL.parse(value)
  return url && (url.protocol === 'https:' || url.protocol === 'http:') ? url.href : null
}

const LAST_WORKSPACE_KEY = 'syna.workspace'

export function rememberWorkspace(slug: string): void {
  try {
    localStorage.setItem(LAST_WORKSPACE_KEY, slug)
  } catch {
    // storage unavailable
  }
}

export function lastWorkspace(): string | null {
  try {
    return localStorage.getItem(LAST_WORKSPACE_KEY)
  } catch {
    return null
  }
}
