import type { Role } from '@/api/hooks'
import { isEmail } from '@/lib/validation'
import type { Member } from './api'

export const UNLIMITED_CLEARANCE = 2147483647
/** The API accepts at most this many emails in one bulk invitation. */
export const MAX_BULK_INVITES = 100

/**
 * The emails in pasted text: separated by commas, semicolons, spaces or new
 * lines, also as "Name <email>". Duplicates are dropped, case aside.
 */
export function parseEmails(text: string): { valid: string[]; invalid: string[] } {
  const valid: string[] = []
  const invalid: string[] = []
  const seen = new Set<string>()
  const tokens = text
    .replace(/[<>"]/g, ' ')
    .split(/[\s,;]+/)
    .filter(Boolean)
  for (const token of tokens) {
    // Words around an address, such as a name before <email>, are not addresses.
    if (!token.includes('@')) continue
    const email = token.toLowerCase()
    if (seen.has(email)) continue
    seen.add(email)
    if (isEmail(email)) valid.push(email)
    else invalid.push(token)
  }
  return { valid, invalid }
}

/** An owner who can act: active membership and active account. */
function isActingOwner(member: Member): boolean {
  return member.role === 'owner' && member.status === 'active' && member.account_active
}

/** True when this member is the only owner able to act, so they must stay an active owner. */
export function isLastOwner(member: Member, members: Member[]): boolean {
  return (
    isActingOwner(member) &&
    !members.some((other) => other.user_id !== member.user_id && isActingOwner(other))
  )
}

/** Whether `actor` may change `member` at all: only owners change owners. */
export function canManage(actorRole: Role, member: Member): boolean {
  if (actorRole !== 'owner' && actorRole !== 'admin') return false
  return member.role !== 'owner' || actorRole === 'owner'
}

/** The roles `actor` can give: the owner role only by an owner. */
export function grantableRoles(actorRole: Role): Role[] {
  return actorRole === 'owner'
    ? ['viewer', 'editor', 'admin', 'owner']
    : ['viewer', 'editor', 'admin']
}

/** A member's name, with the email added when someone else in `members` has the same name. */
export function memberLabel(
  member: Pick<Member, 'user_id' | 'name' | 'email'>,
  members: Pick<Member, 'user_id' | 'name'>[],
) {
  const shared = members.some(
    (other) => other.user_id !== member.user_id && other.name === member.name,
  )
  return shared && member.email ? `${member.name} (${member.email})` : member.name
}
