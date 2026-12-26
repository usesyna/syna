import { hasDuty, isAdminRole } from '@/api/hooks'
import type { Duty, Role, Workspace } from '@/api/hooks'
import { isEmail } from '@/lib/validation'
import type { Member } from './api'

export const UNLIMITED_CLEARANCE = 2147483647
/** The API accepts at most this many emails in one bulk invitation. */
export const MAX_BULK_INVITES = 100

/**
 * The emails in pasted text: separated by commas, semicolons, spaces or new lines, also as
 * "Name <email>". Duplicates are dropped, case aside. Any other word is named as invalid:
 * a name typed alone would otherwise leave somebody out in silence.
 */
export function parseEmails(text: string): { valid: string[]; invalid: string[] } {
  const valid: string[] = []
  const invalid: string[] = []
  const seen = new Set<string>()
  const tokens = text
    // The name before <email> goes away, not another address written before it.
    .replace(/("[^"]*"\s*|[^<>",;\n]*)<([^<>]*)>/g, (_, name: string, email: string) => {
      const before = name.startsWith('"') ? [] : name.split(/\s+/).filter((w) => w.includes('@'))
      return ` ${[...before, email.trim()].join(' ')} `
    })
    .split(/[\s,;]+/)
    .filter(Boolean)
  for (const token of tokens) {
    const email = token.toLowerCase()
    if (seen.has(email)) continue
    seen.add(email)
    if (isEmail(email)) valid.push(email)
    else invalid.push(token)
  }
  return { valid, invalid }
}

/** The first name an address holds, such as `marta.villa@`, or null: never a guess. */
export function nameInAddress(email: string): string | null {
  const [first, last] = (email.split('@')[0] ?? '').split(/[._-]/)
  if (!first || !last || !/^\p{L}{2,}$/u.test(first) || !/^\p{L}{2,}$/u.test(last)) return null
  return first.charAt(0).toUpperCase() + first.slice(1).toLowerCase()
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

/**
 * Whether `actor` may change `member` at all: only owners change owners, and who looks after
 * the people changes nobody who runs the workspace or a part of it, as `duties` says.
 */
export function canManage(
  actor: Pick<Workspace, 'role' | 'duties'>,
  member: Pick<Member, 'role'>,
  duties: Duty[] = [],
): boolean {
  if (isAdminRole(actor.role)) return member.role !== 'owner' || actor.role === 'owner'
  return hasDuty(actor, 'people') && !isAdminRole(member.role) && !duties.length
}

/** The roles `actor` can give to somebody who has `given`: more than their own only by an owner. */
export function grantableRoles(actor: Role, given?: Role, external = false): Role[] {
  const all: Role[] = ['viewer', 'editor', 'admin', 'owner']
  const most = { owner: 4, admin: 2, editor: 2, viewer: 1, guest: 0 }[actor]
  // Who comes from outside administers nothing.
  return all.filter(
    (role, index) => index < (external ? Math.min(most, 2) : most) || role === given,
  )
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
