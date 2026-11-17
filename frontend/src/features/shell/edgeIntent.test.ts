import { describe, expect, it } from 'vitest'
import { createEdgeIntent, EDGE_INTENT_MS } from './edgeIntent'

const at = (x: number, t: number, extra: { buttons?: number; pointerType?: string } = {}) => ({
  x,
  t,
  buttons: extra.buttons ?? 0,
  pointerType: extra.pointerType ?? 'mouse',
})

describe('edge intent', () => {
  it('opens once the pointer has stayed near the edge', () => {
    const intent = createEdgeIntent()
    expect(intent.move(at(200, 0))).toBe('idle')
    expect(intent.move(at(16, 100))).toBe('wait')
    expect(intent.due(100 + EDGE_INTENT_MS - 1)).toBe(false)
    expect(intent.due(100 + EDGE_INTENT_MS)).toBe(true)
  })

  it('opens while the pointer keeps coming left inside the zone', () => {
    const intent = createEdgeIntent()
    intent.move(at(22, 0))
    expect(intent.move(at(14, 60))).toBe('wait')
    expect(intent.move(at(8, EDGE_INTENT_MS))).toBe('open')
  })

  it('opens at once when the pointer slows down at the very edge', () => {
    const intent = createEdgeIntent()
    intent.move(at(10, 0))
    expect(intent.move(at(1, 40))).toBe('open')
  })

  it('waits when the pointer reaches the edge fast, on its way out of the window', () => {
    const intent = createEdgeIntent()
    intent.move(at(300, 0))
    expect(intent.move(at(0, 16))).toBe('wait')
    // It left the window: nothing opens.
    intent.reset()
    expect(intent.due(16 + EDGE_INTENT_MS)).toBe(false)
  })

  it('forgets a pointer that crossed the zone and went back to the page', () => {
    const intent = createEdgeIntent()
    expect(intent.move(at(20, 0))).toBe('wait')
    expect(intent.move(at(60, 30))).toBe('idle')
    expect(intent.due(EDGE_INTENT_MS)).toBe(false)
  })

  it('never opens during a drag or a selection, nor for a touch', () => {
    const intent = createEdgeIntent()
    expect(intent.move(at(1, 0, { buttons: 1 }))).toBe('idle')
    expect(intent.move(at(1, 200, { buttons: 1 }))).toBe('idle')
    expect(intent.due(400)).toBe(false)
    expect(intent.move(at(1, 500, { pointerType: 'touch' }))).toBe('idle')
  })
})
