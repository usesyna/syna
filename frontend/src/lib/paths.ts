/** URL builders, so links between features agree on the structure. */
export const paths = {
  root: '/',
  setup: '/setup',
  login: (next?: string) => (next ? `/login?next=${encodeURIComponent(next)}` : '/login'),
  invite: (token: string) => `/invite/${encodeURIComponent(token)}`,
  workspace: (workspace: string) => `/w/${workspace}`,
  ask: (workspace: string) => `/w/${workspace}/ask`,
  memories: (workspace: string) => `/w/${workspace}/memories`,
  memory: (workspace: string, itemId: string) => `/w/${workspace}/memories/${itemId}`,
  memoryTrash: (workspace: string) => `/w/${workspace}/memories/trash`,
  review: (workspace: string) => `/w/${workspace}/review`,
  search: (workspace: string, query?: string) =>
    query ? `/w/${workspace}/search?q=${encodeURIComponent(query)}` : `/w/${workspace}/search`,
  sources: (workspace: string) => `/w/${workspace}/sources`,
  people: (workspace: string) => `/w/${workspace}/people`,
  conversations: (workspace: string, view?: 'threads' | 'saved' | 'unread' | 'scheduled') =>
    view ? `/w/${workspace}/c/${view}` : `/w/${workspace}/c`,
  /** A conversation; with a message, opened at that message and highlighted. */
  conversation: (workspace: string, conversationId: string, messageId?: string) =>
    `/w/${workspace}/c/${conversationId}${messageId ? `?message=${encodeURIComponent(messageId)}` : ''}`,
  /** A thread of a conversation, opened next to it. */
  conversationThread: (workspace: string, conversationId: string, rootId: string) =>
    `/w/${workspace}/c/${conversationId}/t/${rootId}`,
  /** The notification centre as a page: what a phone opens. */
  notifications: (workspace: string) => `/w/${workspace}/notifications`,
  project: (workspace: string, project: string) => `/w/${workspace}/p/${project}`,
  settings: (workspace: string, section?: SettingsSection) =>
    section ? `/w/${workspace}/settings/${section}` : `/w/${workspace}/settings`,
  projectSettings: (workspace: string, project: string) =>
    `/w/${workspace}/settings/projects/${project}`,
  account: '/account',
  security: '/account/security',
  /** Two-step enrolment, returning to `next` once the recovery codes are saved. */
  enrolTwoStep: (next?: string) =>
    `/account/security?setup=1${next ? `&next=${encodeURIComponent(next)}` : ''}`,
  tokens: '/account/tokens',
  /** Guided setup of an agent; `workspace` starts the token from that workspace. */
  connectAgent: (workspace?: string) =>
    workspace ? `/connect-agent?workspace=${encodeURIComponent(workspace)}` : '/connect-agent',
  notificationSettings: '/account/notifications',
  /** The page the one-click link of a notification e-mail opens. */
  emailUnsubscribe: (token: string) => `/email/unsubscribe?token=${encodeURIComponent(token)}`,
  admin: (section?: AdminSection) => (section ? `/admin/${section}` : '/admin'),
}

export type SettingsSection =
  'projects' | 'access' | 'levels' | 'models' | 'activity' | 'sharing' | 'data' | 'emoji' | 'bots'
export type AdminSection = 'sign-in' | 'status' | 'usage' | 'activity'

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
