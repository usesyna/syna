import { describe, expect, it } from 'vitest'
import type { Member } from './api'
import { canManage, grantableRoles, isLastOwner, parseEmails } from './rules'

function member(id: string, role: Member['role'], extra: Partial<Member> = {}): Member {
  return {
    user_id: id,
    name: id,
    avatar_url: null,
    email: `${id}@x.com`,
    role,
    clearance_rank: 10,
    status: 'active',
    account_active: true,
    joined_at: '2026-01-01T00:00:00Z',
    ...extra,
  }
}

describe('parseEmails', () => {
  it('splits on commas, spaces and lines, and drops duplicates', () => {
    expect(parseEmails('a@x.com, B@x.com\nb@x.com; Carol <c@x.com>')).toEqual({
      valid: ['a@x.com', 'b@x.com', 'c@x.com'],
      invalid: [],
    })
  })

  it('reports what is not an address', () => {
    expect(parseEmails('a@x.com oops@ @nope')).toEqual({
      valid: ['a@x.com'],
      invalid: ['oops@', '@nope'],
    })
  })
})

describe('isLastOwner', () => {
  it('is true only for the one owner who can act', () => {
    const ada = member('ada', 'owner')
    const bob = member('bob', 'owner', { status: 'suspended' })
    expect(isLastOwner(ada, [ada, bob])).toBe(true)
    expect(isLastOwner(ada, [ada, member('cy', 'owner')])).toBe(false)
    expect(isLastOwner(bob, [ada, bob])).toBe(false)
  })
})

describe('canManage and grantableRoles', () => {
  it('keeps owners for owners', () => {
    expect(canManage('admin', member('o', 'owner'))).toBe(false)
    expect(canManage('admin', member('e', 'editor'))).toBe(true)
    expect(canManage('editor', member('e', 'viewer'))).toBe(false)
    expect(grantableRoles('admin')).not.toContain('owner')
    expect(grantableRoles('owner')).toContain('owner')
  })
})
