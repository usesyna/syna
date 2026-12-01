import { describe, expect, it } from 'vitest'
import {
  audienceOf,
  buildChecklist,
  hasVerifiedAnswer,
  isSettled,
  indexingSources,
} from './checklist'

const base = {
  kind: 'company' as const,
  audience: 'admin' as const,
  modelConfigured: false,
  sourceCount: 0,
  readableItems: false,
  sourceItems: false,
  wroteContent: false,
  browsed: false,
  opened: false,
  indexingSources: 0,
  extraProjects: 0,
  writableProject: true,
  hasPages: false,
  answered: false,
  memberCount: 1,
  pendingInvites: 0,
  agentsAvailable: true,
  agentCalls: 0,
}

type Input = Partial<Omit<typeof base, 'audience' | 'kind'>> & {
  audience?: 'admin' | 'editor' | 'reader'
  kind?: 'company' | 'personal'
}

const ids = (steps: { id: string }[]) => steps.map((step) => step.id)
const find = (input: Input, id: string) =>
  buildChecklist({ ...base, ...input }).find((step) => step.id === id)
const done = (input: Input, id: string) => find(input, id)?.done

describe('buildChecklist', () => {
  it('lists four steps towards the first answer, then the optional ones, none done on a new instance', () => {
    const steps = buildChecklist(base)
    expect(ids(steps.filter((step) => !step.optional))).toEqual([
      'project',
      'content',
      'model',
      'answer',
    ])
    expect(ids(steps.filter((step) => step.optional))).toEqual(['source', 'invite', 'agent'])
    expect(steps.every((step) => step.done === false)).toBe(true)
  })

  it('has no project step and nobody to invite in a personal workspace', () => {
    const steps = ids(buildChecklist({ ...base, kind: 'personal' }))
    expect(steps).not.toContain('invite')
    expect(steps).not.toContain('project')
  })

  it('has seven steps for an owner and four for someone using Syna alone', () => {
    expect(ids(buildChecklist(base))).toEqual([
      'project',
      'content',
      'model',
      'answer',
      'source',
      'invite',
      'agent',
    ])
    const personal = { ...base, kind: 'personal' as const }
    expect(ids(buildChecklist(personal))).toEqual(['content', 'model', 'answer', 'agent'])
  })

  it('keeps the model step listed, ticked, once a model is ready', () => {
    const personal = { ...base, kind: 'personal' as const, modelConfigured: true }
    expect(ids(buildChecklist(personal))).toEqual(['content', 'model', 'answer', 'agent'])
    expect(done({ ...personal }, 'model')).toBe(true)
  })

  it('does not offer a source to someone using Syna alone, with or without agents', () => {
    for (const agentsAvailable of [true, false]) {
      const personal = { ...base, kind: 'personal' as const, agentsAvailable }
      expect(ids(buildChecklist(personal))).not.toContain('source')
    }
  })

  it('reflects a project, a page or a ready source, a model, a teammate or an invitation', () => {
    expect(done({ extraProjects: 1 }, 'project')).toBe(true)
    expect(done({ readableItems: true }, 'content')).toBe(true)
    expect(done({ hasPages: true }, 'content')).toBe(true)
    expect(done({ modelConfigured: true }, 'model')).toBe(true)
    expect(done({ sourceCount: 2 }, 'source')).toBe(true)
    expect(done({ memberCount: 2 }, 'invite')).toBe(true)
    expect(done({ pendingInvites: 1 }, 'invite')).toBe(true)
  })

  it('lets either proof of content complete the step, and stays unknown only when neither does', () => {
    expect(done({ readableItems: true, hasPages: undefined }, 'content')).toBe(true)
    expect(done({ readableItems: undefined, hasPages: true }, 'content')).toBe(true)
    expect(done({ readableItems: false, hasPages: undefined }, 'content')).toBeUndefined()
    expect(done({ readableItems: undefined, hasPages: false }, 'content')).toBeUndefined()
    expect(done({ readableItems: false, hasPages: false }, 'content')).toBe(false)
  })

  it('counts the first answer only when it finished with a readable source', () => {
    expect(done({ answered: true }, 'answer')).toBe(true)
    expect(done({ answered: false }, 'answer')).toBe(false)
  })

  it('makes the first answer wait for a model, then for content', () => {
    expect(find({}, 'answer')?.wait).toBe('model')
    expect(find({ modelConfigured: true }, 'answer')?.wait).toBe('content')
    expect(find({ modelConfigured: true, hasPages: true }, 'answer')?.wait).toBeUndefined()
  })

  it('leaves out what the instance or the account cannot do', () => {
    expect(ids(buildChecklist({ ...base, agentsAvailable: false }))).not.toContain('agent')
  })

  it('counts an agent that made a call', () => {
    expect(done({ agentCalls: 3 }, 'agent')).toBe(true)
    expect(done({ agentCalls: 0 }, 'agent')).toBe(false)
  })

  it('does not claim anything while the API has not answered', () => {
    const steps = buildChecklist({ ...base, modelConfigured: undefined, readableItems: undefined })
    expect(find({ modelConfigured: undefined }, 'model')?.done).toBeUndefined()
    expect(steps.find((step) => step.id === 'content')?.done).toBeUndefined()
    expect(isSettled(steps)).toBe(false)
    expect(isSettled(buildChecklist(base))).toBe(true)
  })

  describe('a connected source', () => {
    it('is connected at once but gives content only once its items can be read', () => {
      const pending = { sourceCount: 1, indexingSources: 1 }
      expect(done(pending, 'source')).toBe(true)
      expect(done(pending, 'content')).toBe(false)
      expect(find({ ...pending, modelConfigured: true }, 'answer')?.wait).toBe('indexing')
    })

    it('keeps the manual content actions of a writer while the source indexes', () => {
      const pending = { sourceCount: 1, indexingSources: 1, extraProjects: 1 }
      expect(find(pending, 'content')?.wait).toBeUndefined()
      expect(find({ ...pending, audience: 'editor' }, 'content')?.wait).toBeUndefined()
      expect(find({ ...pending, audience: 'reader' }, 'browse')?.wait).toBeUndefined()
    })

    it('does not help while nothing can be read within what the model may process', () => {
      const restricted = { sourceCount: 1, indexingSources: 0, extraProjects: 1 }
      expect(done(restricted, 'content')).toBe(false)
      expect(find(restricted, 'content')?.wait).toBeUndefined()
      expect(done({ ...restricted, readableItems: true }, 'content')).toBe(true)
    })

    it('lets a reader see items of a source they cannot manage', () => {
      expect(
        find({ audience: 'reader', sourceCount: 0, readableItems: true }, 'browse')?.wait,
      ).toBeUndefined()
    })
  })

  describe('an empty company workspace', () => {
    it('waits for a project before content and sources, then offers them', () => {
      expect(find({}, 'content')?.wait).toBe('project')
      expect(find({}, 'source')?.wait).toBe('project')
      expect(find({ extraProjects: 1 }, 'content')?.wait).toBeUndefined()
      expect(find({ extraProjects: 1 }, 'source')?.wait).toBeUndefined()
    })

    it('does not make a personal workspace wait for a project', () => {
      expect(find({ kind: 'personal' }, 'content')?.wait).toBeUndefined()
    })
  })

  describe('by audience', () => {
    it('gives an editor contribution where they write, and no administration', () => {
      const steps = buildChecklist({ ...base, audience: 'editor' })
      expect(ids(steps)).toEqual(['content', 'answer', 'source'])
      expect(find({ audience: 'editor' }, 'content')?.wait).toBeUndefined()
      expect(find({ audience: 'editor', writableProject: false }, 'content')?.wait).toBe('access')
      expect(find({ audience: 'editor' }, 'answer')?.wait).toBe('modelAdmin')
    })

    it('guides a reader through the projects, a shared page and the first answer', () => {
      const steps = buildChecklist({ ...base, audience: 'reader' })
      expect(ids(steps)).toEqual(['browse', 'shared', 'answer'])
      expect(steps.every((step) => !step.optional)).toBe(true)
    })

    it('tracks browsing the projects and opening shared content apart', () => {
      const reader = { audience: 'reader' as const, hasPages: true }
      expect(done({ ...reader, browsed: true }, 'browse')).toBe(true)
      expect(done({ ...reader, browsed: true }, 'shared')).toBe(false)
      expect(done({ ...reader, opened: true }, 'browse')).toBe(false)
      expect(done({ ...reader, opened: true }, 'shared')).toBe(true)
    })

    it('never makes a reader wait to browse, whatever the model may process', () => {
      const restricted = { audience: 'reader' as const, hasPages: false, readableItems: false }
      expect(find(restricted, 'browse')?.wait).toBeUndefined()
      expect(find(restricted, 'shared')?.wait).toBeUndefined()
      expect(find({ ...restricted, modelConfigured: true }, 'answer')?.wait).toBe('content')
    })

    it('counts what a teammate wrote for the people who run the workspace, not for an editor', () => {
      const populated = { hasPages: true, readableItems: true, extraProjects: 1 }
      expect(done({ ...populated, audience: 'admin' }, 'content')).toBe(true)
      expect(done({ ...populated, kind: 'personal' }, 'content')).toBe(true)
      expect(done({ ...populated, audience: 'editor' }, 'content')).toBe(false)
      expect(find({ ...populated, audience: 'editor' }, 'content')?.wait).toBeUndefined()
      expect(done({ ...populated, audience: 'editor', wroteContent: true }, 'content')).toBe(true)
      expect(done({ ...populated, audience: 'reader' }, 'browse')).toBe(false)
    })

    it('offers the agent step to administrators only', () => {
      expect(ids(buildChecklist({ ...base, audience: 'admin' }))).toContain('agent')
      expect(ids(buildChecklist({ ...base, audience: 'editor' }))).not.toContain('agent')
      expect(ids(buildChecklist({ ...base, audience: 'reader' }))).not.toContain('agent')
    })

    it('maps workspace roles', () => {
      expect(audienceOf('owner')).toBe('admin')
      expect(audienceOf('admin')).toBe('admin')
      expect(audienceOf('editor')).toBe('editor')
      expect(audienceOf('viewer')).toBe('reader')
      expect(audienceOf('guest')).toBeUndefined()
    })
  })
})

describe('hasVerifiedAnswer', () => {
  const source = { state: 'available' }
  const turn = (patch: object) => ({
    outcome: 'answered',
    stopped: false,
    sources: [source],
    ...patch,
  })
  const check = (...turns: object[]) =>
    hasVerifiedAnswer({ turns } as unknown as Parameters<typeof hasVerifiedAnswer>[0])

  it('counts a finished answer with a readable source', () => {
    expect(check(turn({}))).toBe(true)
  })

  it('does not count a question without sources, stopped, restricted or not answered', () => {
    expect(check()).toBe(false)
    expect(check(turn({ sources: [] }))).toBe(false)
    expect(check(turn({ outcome: 'not_covered' }))).toBe(false)
    expect(check(turn({ outcome: 'provider_error' }))).toBe(false)
    expect(check(turn({ stopped: true }))).toBe(false)
    expect(check(turn({ withheld: true }))).toBe(false)
    expect(check(turn({ sources: [{ state: 'restricted' }, { state: 'removed' }] }))).toBe(false)
  })

  it('counts a later successful turn after an unanswered one', () => {
    expect(check(turn({ sources: [] }), turn({}))).toBe(true)
  })
})

describe('indexingSources', () => {
  const source = (patch: object = {}) => ({
    state: 'active',
    level_rank: 1,
    health: { running: false, item_count: 3 },
    ...patch,
  })

  it('counts only a first sync with nothing indexed yet', () => {
    const first = source({ health: { running: true, item_count: 0 } })
    expect(indexingSources([first], null)).toBe(1)
    // A refresh of a source that has items, or a sync that finished empty, waits for nothing.
    expect(indexingSources([source({ health: { running: true, item_count: 4 } })], null)).toBe(0)
    expect(indexingSources([source({ health: { running: false, item_count: 0 } })], null)).toBe(0)
    expect(indexingSources([source()], null)).toBe(0)
  })

  it('ignores sources that are not active or above the processing ceiling', () => {
    const first = { health: { running: true, item_count: 0 } }
    expect(indexingSources([source({ ...first, state: 'draft' })], null)).toBe(0)
    expect(indexingSources([source({ ...first, level_rank: 3 })], 2)).toBe(0)
    expect(indexingSources([source({ ...first, level_rank: 2 })], 2)).toBe(1)
  })
})
