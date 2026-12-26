import { describe, expect, it } from 'vitest'
import type { Member } from './api'
import {
  canManage,
  grantableRoles,
  isLastOwner,
  memberLabel,
  nameInAddress,
  parseEmails,
} from './rules'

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
    all_projects: true,
    is_external: false,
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

describe('names around addresses', () => {
  it('drops the name of "Name <email>", never another address or a word alone', () => {
    expect(parseEmails('"Villa, Marta" <m@x.com>, a@x.com Bob B <b@x.com>')).toEqual({
      valid: ['m@x.com', 'a@x.com', 'b@x.com'],
      invalid: [],
    })
    expect(parseEmails('a@x.com, marta').invalid).toEqual(['marta'])
  })

  it('reads a name only where the address has one', () => {
    expect(nameInAddress('marta.villa@x.com')).toBe('Marta')
    expect(nameInAddress('info@x.com')).toBeNull()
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
    expect(canManage({ role: 'admin', duties: [] }, member('o', 'owner'))).toBe(false)
    expect(canManage({ role: 'admin', duties: [] }, member('e', 'editor'))).toBe(true)
    expect(canManage({ role: 'editor', duties: [] }, member('e', 'viewer'))).toBe(false)
    expect(grantableRoles('admin')).toEqual(['viewer', 'editor'])
    // Somebody an owner made an admin keeps the choice they have.
    expect(grantableRoles('admin', 'admin')).toEqual(['viewer', 'editor', 'admin'])
    expect(grantableRoles('viewer')).toEqual(['viewer'])
    expect(grantableRoles('owner')).toContain('owner')
    expect(grantableRoles('owner', undefined, true)).toEqual(['viewer', 'editor'])
  })

  it('lets who looks after the people change only who runs nothing', () => {
    const actor = { role: 'editor', duties: ['people'] } as const
    const may = (role: 'editor' | 'admin' | 'owner', duties: ('ai' | 'people')[] = []) =>
      canManage({ ...actor, duties: [...actor.duties] }, member('x', role), duties)
    expect(may('editor')).toBe(true)
    expect(may('admin')).toBe(false)
    expect(may('owner')).toBe(false)
    expect(may('editor', ['ai'])).toBe(false)
    expect(canManage({ role: 'editor', duties: ['security'] }, member('x', 'viewer'))).toBe(false)
  })
})

describe('memberLabel', () => {
  it('adds the email only for people who share a name', () => {
    const members = [
      { user_id: 'a', name: 'Daniel Okafor', email: 'daniel@example.com' },
      { user_id: 'b', name: 'Daniel Okafor', email: 'reader@example.com' },
      { user_id: 'c', name: 'Maya Chen', email: 'maya@example.com' },
    ]
    expect(members.map((member) => memberLabel(member, members))).toEqual([
      'Daniel Okafor (daniel@example.com)',
      'Daniel Okafor (reader@example.com)',
      'Maya Chen',
    ])
  })
})
