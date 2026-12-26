import { isAdminRole } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'

/** Someone who is a guest of this workspace: they take part in the conversations they were added to and read the pages shared with them, and nothing else. */
export function isGuest(workspace: Pick<Workspace, 'role'> | undefined): boolean {
  return workspace?.role === 'guest'
}

/**
 * What a guest may open in a workspace: their conversations, the pages shared with
 * them, the notification centre, and Settings (their own pages, and who decides the rules of each
 * workspace). Every other address is for members, and the server refuses it anyway.
 */
export function guestMay(pathname: string, slug: string): boolean {
  if (pathname === '/messages' || pathname.startsWith('/messages/')) return true
  const base = `/w/${slug}`
  if (pathname === `${base}/c` || pathname.startsWith(`${base}/c/`)) return true
  if (pathname === `${base}/notifications`) return true
  // The pages shared with them, one by one.
  if (pathname.startsWith(`${base}/shared/`)) return true
  if (pathname === '/settings' || pathname.startsWith('/settings/')) return true
  return pathname === '/account' || pathname.startsWith('/account/')
}

/** The workspace's own home is for members: a guest lands on their conversations instead. */
export function isWorkspaceHome(pathname: string, slug: string): boolean {
  return pathname === `/w/${slug}` || pathname === `/w/${slug}/`
}

/**
 * Whether this person may invite guests into a channel, by the workspace setting `guests`:
 * nobody, the admins, or the admins and the managers of the channel.
 */
export function mayInviteGuests(
  workspace: Pick<Workspace, 'role' | 'guests'>,
  managesChannel: boolean,
): boolean {
  if (!workspace.guests || workspace.guests === 'off') return false
  if (isAdminRole(workspace.role)) return true
  return workspace.guests === 'managers' && managesChannel
}
