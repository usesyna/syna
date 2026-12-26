import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import type { Rule } from './api'
import { behaviourChanges, checkDraft, defaultAction, draftOf, newDraft, problemOf } from './draft'

function refusal(code: string, params: Record<string, unknown> = {}) {
  return new ApiError(422, { code, detail: 'English words', params })
}

describe('a rule that posts in a channel', () => {
  it('places each refusal of the channel on the action, with its reason', () => {
    expect(problemOf(refusal('automation_rule.channel_audience', { reason: 'guest' }))).toEqual({
      part: 'action',
      key: 'channelGuest',
    })
    expect(problemOf(refusal('automation_rule.channel_audience', { reason: 'project' }))).toEqual({
      part: 'action',
      key: 'channelProject',
    })
    expect(problemOf(refusal('automation_rule.channel_audience', { reason: 'level' }))).toEqual({
      part: 'action',
      key: 'channelLevel',
    })
    expect(problemOf(refusal('automation_rule.channel_target'))).toEqual({
      part: 'action',
      key: 'channelTarget',
    })
    expect(problemOf(new ApiError(404, { code: 'conversation.not_found' }))).toEqual({
      part: 'action',
      key: 'channelMissing',
    })
  })

  it('needs a channel to post a digest in, and people or a channel to notify', () => {
    const digest = {
      ...newDraft(null),
      trigger: { type: 'manual' as const },
      action: { ...defaultAction('digest'), target: 'channel' as const },
    }
    expect(checkDraft(digest)).toEqual([{ part: 'action', key: 'channelRequired' }])
    const notify = { ...newDraft(null), action: defaultAction('notify') }
    expect(checkDraft(notify)).toEqual([{ part: 'action', key: 'peopleRequired' }])
    const toChannel = { type: 'notify' as const, user_ids: [], conversation_id: 'c1' }
    expect(checkDraft({ ...notify, action: toChannel })).toEqual([])
  })
})

describe('a rule that sends to a webhook', () => {
  it('needs a webhook and reacts to a change only', () => {
    const draft = { ...newDraft(null), action: defaultAction('webhook') }
    expect(checkDraft(draft)).toEqual([{ part: 'action', key: 'webhookRequired' }])
    const chosen = { type: 'webhook' as const, webhook_id: 'w1', fields: ['title' as const] }
    expect(checkDraft({ ...draft, action: chosen })).toEqual([])
    expect(checkDraft({ ...draft, trigger: { type: 'manual' as const }, action: chosen })).toEqual([
      { part: 'trigger', key: 'eventOnly' },
    ])
  })

  it('places the refusals of its scope on the action, with their reason', () => {
    expect(problemOf(refusal('automation_rule.webhook_scope', { reason: 'project' }))).toEqual({
      part: 'action',
      key: 'webhookProject',
    })
    expect(problemOf(refusal('automation_rule.webhook_scope', { reason: 'level' }))).toEqual({
      part: 'action',
      key: 'webhookLevel',
    })
  })
})

describe('what saving a rule sends', () => {
  const rule = (action: Rule['action']) =>
    ({ ...newDraft(null), id: 'rule', trigger: { type: 'manual' }, action }) as unknown as Rule

  it('is only what was changed here of a living block', () => {
    const block = rule({
      ...defaultAction('living_block'),
      instruction: 'Vendors',
    } as Rule['action'])
    const draft = draftOf(block)
    const shaped = { ...draft, action: { ...draft.action, shape: 'table' } as Rule['action'] }

    expect(behaviourChanges(draft, block)).toEqual({})
    expect(behaviourChanges(shaped, block)).toEqual({ living_block: { shape: 'table' } })
  })

  it('is the whole behaviour of any other rule', () => {
    const summaries = rule(defaultAction('summarise') as Rule['action'])
    const draft = draftOf(summaries)
    expect(behaviourChanges(draft, summaries)).toEqual({
      trigger: draft.trigger,
      conditions: draft.conditions,
      action: draft.action,
    })
  })
})
