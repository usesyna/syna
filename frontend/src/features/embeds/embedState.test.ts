import { describe, expect, it } from 'vitest'
import { clampHeight, embedState, ownViewName, ownViewState } from './embedState'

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

describe('ownViewState', () => {
  it('waits for the view, then shows it', () => {
    expect(ownViewState({ pending: true, found: false, failure: null })).toBe('loading')
    expect(ownViewState({ pending: false, found: true, failure: null })).toBe('ready')
    // A refresh that failed keeps the view read before.
    expect(ownViewState({ pending: false, found: true, failure: 'other' })).toBe('ready')
  })

  it('falls back to the first view only when the server says there is none', () => {
    expect(ownViewState({ pending: false, found: false, failure: 'hidden' })).toBe('fallback')
    // Read, but of another page or database.
    expect(ownViewState({ pending: false, found: false, failure: null })).toBe('fallback')
    // Withdrawn by the server since it was read: the view read before goes too.
    expect(ownViewState({ pending: false, found: true, failure: 'hidden' })).toBe('fallback')
  })

  it('offers to retry when reading it failed otherwise', () => {
    expect(ownViewState({ pending: false, found: false, failure: 'other' })).toBe('error')
  })
})

describe('ownViewName', () => {
  it('names the view after the database, within the length of a view name', () => {
    expect(ownViewName('Tasks', 'Table')).toBe('Tasks')
    expect(ownViewName('  ', 'Table')).toBe('Table')
    const long = ownViewName('x'.repeat(119) + '😀'.repeat(5), 'Table')
    expect(Array.from(long)).toHaveLength(120)
    expect(long.endsWith('😀')).toBe(true)
  })
})
