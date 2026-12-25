import { describe, expect, it } from 'vitest'
import { accessOfPerson, audienceOfProject, visibilityChange } from './access'
import type { AccessMember, AccessOverview } from './api'

const UNLIMITED = 2147483647

function member(
  id: string,
  role: AccessMember['role'],
  clearance: number,
  projects: AccessMember['projects'],
  extra: Partial<AccessMember> = {},
): AccessMember {
  return {
    user_id: id,
    name: id.toUpperCase(),
    email: `${id}@x.com`,
    role,
    clearance_rank: clearance,
    status: 'active',
    account_active: true,
    all_projects: true,
    projects,
    ...extra,
  }
}

const overview: AccessOverview = {
  seats: { members: 3, guests: 0 },
  projects: [
    {
      id: 'general',
      name: 'General',
      slug: 'general',
      visibility: 'workspace',
      default_level_rank: 10,
    },
    { id: 'atlas', name: 'Atlas', slug: 'atlas', visibility: 'private', default_level_rank: 20 },
  ],
  members: [
    member('ada', 'owner', UNLIMITED, [
      { project_id: 'general', role: 'owner', added: false, own_role: null },
      { project_id: 'atlas', role: 'owner', added: false, own_role: null },
    ]),
    member('bob', 'editor', 10, [
      { project_id: 'general', role: 'editor', added: false, own_role: null },
    ]),
    member('cy', 'viewer', 20, [
      { project_id: 'general', role: 'viewer', added: false, own_role: null },
      { project_id: 'atlas', role: 'editor', added: false, own_role: null },
    ]),
    member(
      'dee',
      'editor',
      30,
      [{ project_id: 'general', role: 'editor', added: false, own_role: null }],
      {
        status: 'suspended',
      },
    ),
  ],
}

describe('accessOfPerson', () => {
  it('splits reachable and unreachable projects', () => {
    const bob = accessOfPerson(overview, 'bob')!
    expect(bob.reachable.map((item) => [item.project.name, item.role])).toEqual([
      ['General', 'editor'],
    ])
    expect(bob.unreachable.map((project) => project.name)).toEqual(['Atlas'])
  })

  it('gives a suspended member nothing', () => {
    expect(accessOfPerson(overview, 'dee')!.reachable).toEqual([])
  })
})

describe('audienceOfProject', () => {
  it('lists readers by clearance, then the others', () => {
    const atlas = audienceOfProject(overview, 'atlas')!
    expect(atlas.readers.map((item) => [item.member.user_id, item.role])).toEqual([
      ['ada', 'owner'],
      ['cy', 'editor'],
    ])
    expect(atlas.others.map((item) => item.user_id)).toEqual(['bob', 'dee'])
  })
})

describe('visibilityChange', () => {
  it('opening a private project lets every active member in', () => {
    const change = visibilityChange(overview, 'atlas', 'workspace', ['cy'])
    expect(change.gain.map((item) => item.user_id)).toEqual(['bob'])
  })

  it('opening a private project lets no guest in', () => {
    const [bob] = overview.members.filter((member) => member.user_id === 'bob')
    const guest = { ...bob!, user_id: 'gina', role: 'guest' as const, projects: [] }
    const change = visibilityChange(
      { ...overview, members: [...overview.members, guest] },
      'atlas',
      'workspace',
      [],
    )
    expect(change.gain.map((item) => item.user_id)).not.toContain('gina')
  })

  it('closing a project keeps owners, admins and explicit members', () => {
    const change = visibilityChange(overview, 'general', 'private', ['cy'])
    expect(change.lose.map((item) => item.user_id)).toEqual(['bob'])
  })
})
