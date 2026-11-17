import type { Workspace } from '@/api/hooks'

/** Someone who is a guest of this workspace: they take part in the conversations they were added to, and nothing else. */
export function isGuest(workspace: Pick<Workspace, 'role'> | undefined): boolean {
  return workspace?.role === 'guest'
}

/**
 * What a guest may open in a workspace: their conversations, the notification
 * centre, and the account pages (profile, security, notifications). Every other
 * address is for members, and the server refuses it anyway.
 */
export function guestMay(pathname: string, slug: string): boolean {
  const base = `/w/${slug}`
  if (pathname === `${base}/c` || pathname.startsWith(`${base}/c/`)) return true
  if (pathname === `${base}/notifications`) return true
  return pathname === '/account' || pathname.startsWith('/account/')
}

/** The workspace's own home is for members: a guest lands on their conversations instead. */
export function isWorkspaceHome(pathname: string, slug: string): boolean {
  return pathname === `/w/${slug}` || pathname === `/w/${slug}/`
}
