import { describe, expect, it } from 'vitest'
import { heldBehind, slugOf } from './heldWorkspaces'

const acme = { id: '1', name: 'Acme Corp' }
const zeta = { id: '2', name: 'Zeta Labs' }

describe('slugOf', () => {
  it('follows the addresses the API makes', () => {
    expect(slugOf('Acme Corp')).toBe('acme-corp')
    expect(slugOf('  Café  Münster! ')).toBe('cafe-munster')
  })
})

describe('heldBehind', () => {
  it('picks the workspace the address belongs to', () => {
    expect(heldBehind('acme-corp', [acme, zeta])).toEqual([acme])
  })

  it('offers every workspace that waits when the address matches none', () => {
    expect(heldBehind('something-else', [acme, zeta])).toEqual([acme, zeta])
  })

  it('has nothing to offer when no workspace waits', () => {
    expect(heldBehind('acme-corp', [])).toEqual([])
  })
})
