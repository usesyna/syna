import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { checkDraft, defaultAction, newDraft, problemOf } from './draft'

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
