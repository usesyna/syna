import { describe, expect, it } from 'vitest'
import { buildChecklist, isSettled } from './checklist'

const base = {
  kind: 'company' as const,
  modelConfigured: false,
  sourceCount: 0,
  memberCount: 1,
  pendingInvites: 0,
  hasPassword: true,
  twoStepEnabled: false,
  twoStepAvailable: true,
  agentsAvailable: true,
  agentCalls: 0,
}

const ids = (steps: { id: string }[]) => steps.map((step) => step.id)
const done = (input: Partial<typeof base>, id: string) =>
  buildChecklist({ ...base, ...input }).find((step) => step.id === id)?.done

describe('buildChecklist', () => {
  it('lists the five steps of a company workspace, none of them done on a new instance', () => {
    const steps = buildChecklist(base)
    expect(ids(steps)).toEqual(['model', 'source', 'invite', 'twoStep', 'agent'])
    expect(steps.every((step) => step.done === false)).toBe(true)
  })

  it('has nobody to invite in a personal workspace', () => {
    expect(ids(buildChecklist({ ...base, kind: 'personal' }))).not.toContain('invite')
  })

  it('reflects a model provider, a source, a teammate or an invitation', () => {
    expect(done({ modelConfigured: true }, 'model')).toBe(true)
    expect(done({ sourceCount: 2 }, 'source')).toBe(true)
    expect(done({ memberCount: 2 }, 'invite')).toBe(true)
    expect(done({ pendingInvites: 1 }, 'invite')).toBe(true)
  })

  it('counts two-step verification and an agent that made a call', () => {
    expect(done({ twoStepEnabled: true }, 'twoStep')).toBe(true)
    expect(done({ agentCalls: 3 }, 'agent')).toBe(true)
    expect(done({ agentCalls: 0 }, 'agent')).toBe(false)
  })

  it('leaves out what the instance or the account cannot do', () => {
    expect(ids(buildChecklist({ ...base, hasPassword: false }))).not.toContain('twoStep')
    expect(ids(buildChecklist({ ...base, twoStepAvailable: false }))).not.toContain('twoStep')
    expect(ids(buildChecklist({ ...base, agentsAvailable: false }))).not.toContain('agent')
  })

  it('does not claim anything while the API has not answered', () => {
    const steps = buildChecklist({ ...base, modelConfigured: undefined, sourceCount: undefined })
    expect(steps[0]?.done).toBeUndefined()
    expect(isSettled(steps)).toBe(false)
    expect(isSettled(buildChecklist(base))).toBe(true)
  })
})
