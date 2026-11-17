/** URL builders, so links between features agree on the structure. */
export const paths = {
  root: '/',
  setup: '/setup',
  login: (next?: string) => (next ? `/login?next=${encodeURIComponent(next)}` : '/login'),
  invite: (token: string) => `/invite/${encodeURIComponent(token)}`,
  workspace: (workspace: string) => `/w/${workspace}`,
  ask: (workspace: string) => `/w/${workspace}/ask`,
  memories: (workspace: string) => `/w/${workspace}/memories`,
  review: (workspace: string) => `/w/${workspace}/review`,
  sources: (workspace: string) => `/w/${workspace}/sources`,
  people: (workspace: string) => `/w/${workspace}/people`,
  project: (workspace: string, project: string) => `/w/${workspace}/p/${project}`,
  account: '/account',
  tokens: '/account/tokens',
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
