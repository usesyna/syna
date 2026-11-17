import { describe, expect, it } from 'vitest'
import { clampHeight, embedState } from './embedState'

describe('embedState', () => {
  it('waits while nothing is known', () => {
    expect(embedState({ listed: undefined, target: undefined, failure: null })).toBe('loading')
  })

  it('trusts the references of the page first', () => {
    expect(embedState({ listed: 'restricted', target: { trashed: false }, failure: null })).toBe(
      'restricted',
    )
    expect(embedState({ listed: 'removed', target: undefined, failure: null })).toBe('removed')
  })

  it('shows a target restored since the references were read', () => {
    expect(embedState({ listed: 'removed', target: { trashed: false }, failure: null })).toBe(
      'available',
    )
  })

  it('shows a block just inserted from the target itself', () => {
    expect(embedState({ listed: undefined, target: { trashed: false }, failure: null })).toBe(
      'available',
    )
    expect(embedState({ listed: undefined, target: { trashed: true }, failure: null })).toBe(
      'removed',
    )
  })

  it('never tells a missing target from a forbidden one', () => {
    expect(embedState({ listed: undefined, target: undefined, failure: 'hidden' })).toBe(
      'restricted',
    )
  })

  it('offers a retry when the server could not be reached', () => {
    expect(embedState({ listed: undefined, target: undefined, failure: 'other' })).toBe('error')
  })
})

describe('clampHeight', () => {
  it('keeps a height between the limits', () => {
    expect(clampHeight(50, 160, 720)).toBe(160)
    expect(clampHeight(900, 160, 720)).toBe(720)
    expect(clampHeight(300.4, 160, 720)).toBe(300)
    expect(clampHeight(Number.NaN, 160, 720)).toBe(160)
  })
})
