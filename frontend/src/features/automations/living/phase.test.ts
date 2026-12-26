import { describe, expect, it } from 'vitest'
import { blockPhase, updateTime } from './LivingBlock'

describe('what a living block says of itself', () => {
  it('follows the state the server writes in the document', () => {
    expect(blockPhase('failed', 'ready')).toBe('failed')
    expect(blockPhase('pending', 'pending')).toBe('pending')
    expect(blockPhase('preparing', 'pending')).toBe('preparing')
  })

  it('reads a block written before states existed by its status', () => {
    expect(blockPhase('', 'pending')).toBe('preparing')
    expect(blockPhase('', 'ready')).toBe('ready')
    expect(blockPhase('', 'empty')).toBe('empty')
  })
})

describe('when a living block was updated', () => {
  const now = Date.parse('2027-01-05T12:00:00Z')

  it('counts back within the last day, then gives the day and the hour', () => {
    expect(updateTime('2027-01-05T10:00:00Z', 'en', now)).toBe('2 hours ago')
    expect(updateTime('2027-01-03T10:00:00Z', 'en', now)).toMatch(/Jan 3.*\d{1,2}:\d{2}/)
  })
})
