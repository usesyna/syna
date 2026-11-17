import { describe, expect, it } from 'vitest'
import { mirrorPath } from './mirrors'

describe('mirrorPath', () => {
  it('opens the page a memory item mirrors', () => {
    expect(mirrorPath('acme', 'ops', { page_id: 'p1', whiteboard_id: null })).toBe(
      '/w/acme/p/ops/pages/p1',
    )
  })

  it('opens the whiteboard a memory item mirrors, never a page', () => {
    const path = mirrorPath('acme', 'ops', { page_id: null, whiteboard_id: 'b1' })
    expect(path).toBe('/w/acme/p/ops/whiteboards/b1')
    expect(path).not.toContain('/pages/')
  })

  it('leaves everything else to the memory panel', () => {
    expect(mirrorPath('acme', 'ops', {})).toBeNull()
    expect(mirrorPath('acme', 'ops', { page_id: null, whiteboard_id: null })).toBeNull()
  })
})
