import { describe, expect, it } from 'vitest'
import { blockPhase } from './LivingBlock'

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
