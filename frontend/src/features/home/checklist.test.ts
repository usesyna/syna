import { describe, expect, it } from 'vitest'
import { buildChecklist, isSettled } from './checklist'

const base = {
  kind: 'company' as const,
  modelConfigured: false,
  sourceCount: 0,
  extraProjects: 0,
  hasPages: false,
  conversations: 0,
  memberCount: 1,
  pendingInvites: 0,
  hasPassword: true,
  twoStepEnabled: false,
  twoStepAvailable: true,
  agentsAvailable: true,
  agentCalls: 0,
}

const ids = (steps: { id: string }[]) => steps.map((step) => step.id)
const find = (input: Partial<typeof base>, id: string) =>
  buildChecklist({ ...base, ...input }).find((step) => step.id === id)
const done = (input: Partial<typeof base>, id: string) => find(input, id)?.done

describe('buildChecklist', () => {
  it('lists four steps towards the first answer, then the optional ones, none done on a new instance', () => {
    const steps = buildChecklist(base)
    expect(ids(steps.filter((step) => !step.optional))).toEqual([
      'project',
      'content',
      'model',
      'answer',
    ])
    expect(ids(steps.filter((step) => step.optional))).toEqual([
      'source',
      'invite',
      'twoStep',
      'agent',
    ])
    expect(steps.every((step) => step.done === false)).toBe(true)
  })

  it('has no project step and nobody to invite in a personal workspace', () => {
    const steps = ids(buildChecklist({ ...base, kind: 'personal' }))
    expect(steps).not.toContain('invite')
    expect(steps).not.toContain('project')
  })

  it('asks a personal workspace for a model only while there is none', () => {
    const personal = { ...base, kind: 'personal' as const }
    expect(ids(buildChecklist(personal))).toContain('model')
    expect(ids(buildChecklist({ ...personal, modelConfigured: true }))).not.toContain('model')
    expect(done({ modelConfigured: true }, 'model')).toBe(true)
  })

  it('reflects a project, a page or a source, a model, a teammate or an invitation', () => {
    expect(done({ extraProjects: 1 }, 'project')).toBe(true)
    expect(done({ hasPages: true }, 'content')).toBe(true)
    expect(done({ sourceCount: 2 }, 'content')).toBe(true)
    expect(done({ modelConfigured: true }, 'model')).toBe(true)
    expect(done({ sourceCount: 2 }, 'source')).toBe(true)
    expect(done({ memberCount: 2 }, 'invite')).toBe(true)
    expect(done({ pendingInvites: 1 }, 'invite')).toBe(true)
  })

  it('counts a first question as the first answer', () => {
    expect(done({ conversations: 1 }, 'answer')).toBe(true)
    expect(done({ conversations: 0 }, 'answer')).toBe(false)
  })

  it('makes the first answer wait for a model, then for content', () => {
    expect(find({}, 'answer')?.wait).toBe('model')
    expect(find({ modelConfigured: true }, 'answer')?.wait).toBe('content')
    expect(find({ modelConfigured: true, hasPages: true }, 'answer')?.wait).toBeUndefined()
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
    expect(find({ modelConfigured: undefined }, 'model')?.done).toBeUndefined()
    expect(steps.find((step) => step.id === 'content')?.done).toBeUndefined()
    expect(isSettled(steps)).toBe(false)
    expect(isSettled(buildChecklist(base))).toBe(true)
  })
})
