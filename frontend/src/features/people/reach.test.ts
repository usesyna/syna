import { describe, expect, it } from 'vitest'
import { aboveLimit, inOrder, reachOf, sameReach, seenBy, toggled } from './reach'
import type { ReachProject } from './reach'

const project = (id: string, visibility: 'workspace' | 'private', rank = 10): ReachProject => ({
  id,
  name: id,
  slug: id,
  icon: null,
  visibility,
  archived: false,
  default_level_rank: rank,
})
const projects = [
  project('open', 'workspace'),
  project('ops', 'workspace'),
  project('secret', 'private', 30),
]
const row = (project_id: string, added: boolean, own_role: 'admin' | null = null) => ({
  project_id,
  role: 'editor' as const,
  added,
  own_role,
  added_by: null,
  ends_on: null as string | null,
  group_ids: [],
})

describe('reach', () => {
  it('starts "only some" from everything seen today', () => {
    const now = reachOf(
      {
        all_projects: true,
        projects: [row('open', false), row('ops', false), row('secret', true)],
      },
      projects,
    )
    expect(now.plus).toEqual([{ project_id: 'secret', role: null }])
    expect(seenBy({ ...now, all: false }, projects)).toHaveLength(3)
  })

  it('goes back to "all" with only private projects and own roles', () => {
    const now = reachOf(
      {
        all_projects: false,
        projects: [row('open', true), row('ops', true, 'admin'), row('secret', true)],
      },
      projects,
    )
    expect(now.plus).toEqual([
      { project_id: 'ops', role: 'admin' },
      { project_id: 'secret', role: null },
    ])
  })

  it('gives back the role when a project is ticked again', () => {
    const now = reachOf({ all_projects: false, projects: [row('ops', true, 'admin')] }, projects)
    const without = toggled(now, 'ops', false, now)
    expect(without.only).toEqual([])
    expect(sameReach(toggled(without, 'ops', true, now), now)).toBe(true)
  })

  it('gives a project back with the end it had', () => {
    const until = { ...row('secret', true), ends_on: '2027-03-31' }
    const now = reachOf({ all_projects: false, projects: [until] }, projects)
    expect(now.only).toEqual([{ project_id: 'secret', role: null, ends_on: '2027-03-31' }])
    const back = toggled(toggled(now, 'secret', false, now), 'secret', true, now)
    expect(back.only).toEqual(now.only)
  })

  it('puts private projects last and finds those above a limit', () => {
    expect(inOrder([projects[2]!, projects[0]!]).map((one) => one.id)).toEqual(['open', 'secret'])
    expect(aboveLimit(projects, 10).map((one) => one.id)).toEqual(['secret'])
  })
})
