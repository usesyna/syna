import { describe, expect, it } from 'vitest'
import { pushState } from './push'
import type { PushFacts } from './push'

const base: PushFacts = {
  browserCanPush: true,
  serverCanPush: true,
  permission: 'granted',
  browserSubscribed: true,
  serverKnows: true,
}

describe('pushState', () => {
  it('is on only when the browser and the server both have the device', () => {
    expect(pushState(base)).toBe('on')
    expect(pushState({ ...base, serverKnows: false })).toBe('off')
    expect(pushState({ ...base, browserSubscribed: false })).toBe('off')
  })

  it('says why it cannot work, most basic reason first', () => {
    expect(pushState({ ...base, browserCanPush: false, serverCanPush: false })).toBe('unsupported')
    expect(pushState({ ...base, serverCanPush: false })).toBe('unavailable')
    expect(pushState({ ...base, permission: 'denied' })).toBe('blocked')
  })

  it('asks nothing of a person who has not decided yet', () => {
    expect(pushState({ ...base, permission: 'default', browserSubscribed: false })).toBe('off')
  })
})
