import { describe, expect, it } from 'vitest'
import { LABEL_ZOOM, ellipsis, labelFontSize, labelPriority, placeLabels } from './labels'
import type { LabelBox, LabelContext } from './labels'

const quiet: LabelContext = {
  zoom: 0.3,
  focusId: null,
  selectedId: null,
  centerId: null,
  near: null,
}

describe('labelPriority', () => {
  const plain = { id: 'n', degree: 3, prominent: false }
  const hub = { id: 'h', degree: 40, prominent: true }

  it('shows hubs at any zoom, the rest only when zoomed in', () => {
    expect(labelPriority(hub, quiet)).not.toBeNull()
    expect(labelPriority(plain, quiet)).toBeNull()
    expect(labelPriority(plain, { ...quiet, zoom: LABEL_ZOOM })).not.toBeNull()
  })

  it('puts the focus first, then the selection, the centre, the neighbours and the hubs', () => {
    const context: LabelContext = {
      zoom: 2,
      focusId: 'f',
      selectedId: 's',
      centerId: 'c',
      near: new Set(['n']),
    }
    const order = ['f', 's', 'c', 'n', 'h'].map((id) =>
      labelPriority({ id, degree: id === 'h' ? 40 : 1, prominent: id === 'h' }, context),
    )
    expect(order.every((value) => value !== null)).toBe(true)
    expect(order).toEqual([...order].sort((a, b) => b! - a!))
    // While something is in focus, the ordinary nodes keep quiet, even zoomed in.
    expect(labelPriority({ id: 'x', degree: 1, prominent: false }, context)).toBeNull()
  })
})

describe('placeLabels', () => {
  const box = (id: string, x: number, y: number, priority: number): LabelBox => ({
    id,
    x,
    y,
    width: 80,
    height: 16,
    priority,
  })
  const view = { width: 400, height: 300 }

  it('never lets two labels overlap, keeping the one that matters more', () => {
    const placed = placeLabels(
      [box('low', 10, 10, 1), box('high', 40, 14, 5), box('apart', 200, 10, 1)],
      view,
    )
    expect([...placed].sort()).toEqual(['apart', 'high'])
  })

  it('leaves out what falls outside the view', () => {
    expect(placeLabels([box('out', 500, 10, 1)], view).size).toBe(0)
  })

  it('holds for many labels at once', () => {
    const boxes = Array.from({ length: 400 }, (_, index) =>
      box(`n${index}`, (index * 37) % 380, (index * 53) % 280, index % 7),
    )
    const placed = placeLabels(boxes, view)
    const kept = boxes.filter((item) => placed.has(item.id))
    expect(kept.length).toBeGreaterThan(5)
    for (let i = 0; i < kept.length; i += 1) {
      for (let j = i + 1; j < kept.length; j += 1) {
        const [a, b] = [kept[i]!, kept[j]!]
        const overlap =
          a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y
        expect(overlap).toBe(false)
      }
    }
  })
})

describe('labelFontSize and ellipsis', () => {
  it('keeps labels readable whatever the zoom, within limits', () => {
    expect(labelFontSize(0.05, false)).toBe(11.5)
    expect(labelFontSize(3, false)).toBe(14)
    expect(labelFontSize(1, true)).toBeGreaterThan(labelFontSize(1, false))
  })

  it('shortens a long name with an ellipsis', () => {
    expect(ellipsis('A very long title indeed', 10)).toBe('A very lo…')
    expect(ellipsis('Short', 10)).toBe('Short')
  })
})
