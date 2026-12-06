import { describe, expect, it } from 'vitest'
import { memoryDestination, pageDestination } from './destination'

describe('short link destinations', () => {
  it('builds the full address of a page', () => {
    expect(pageDestination('acme', 'atlas', 'p1')).toBe('/w/acme/p/atlas/pages/p1')
  })

  it('builds the full address of a memory item', () => {
    expect(memoryDestination('acme', 'm1')).toBe('/w/acme/memories/m1')
  })

  it('preserves the selected view and open row', () => {
    expect(pageDestination('acme', 'atlas', 'p1', '?v=v1&row=r1')).toBe(
      '/w/acme/p/atlas/pages/p1?v=v1&row=r1',
    )
  })
})
