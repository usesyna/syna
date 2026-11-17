import { describe, expect, it } from 'vitest'
import { buildChecklist } from './checklist'

const ids = (steps: { id: string }[]) => steps.map((step) => step.id)

describe('buildChecklist', () => {
  it('skips inviting in a personal workspace', () => {
    expect(ids(buildChecklist({ kind: 'personal', canInvite: true }))).toEqual([
      'source',
      'page',
      'ask',
    ])
  })

  it('starts a company workspace with inviting, for admins only', () => {
    expect(ids(buildChecklist({ kind: 'company', canInvite: true }))[0]).toBe('invite')
    expect(ids(buildChecklist({ kind: 'company', canInvite: false }))).not.toContain('invite')
  })

  it('counts inviting as done once someone joined or was invited', () => {
    const step = (memberCount: number, pendingInvites: number) =>
      buildChecklist({ kind: 'company', canInvite: true, memberCount, pendingInvites })[0]?.done
    expect(step(1, 0)).toBe(false)
    expect(step(1, 1)).toBe(true)
    expect(step(2, 0)).toBe(true)
  })
})
