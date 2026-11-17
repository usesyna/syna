import { describe, expect, it } from 'vitest'
import { groupSecret, recoveryFileText } from './twoStep'

describe('groupSecret', () => {
  it('splits the secret in groups of four', () => {
    expect(groupSecret('JBSWY3DPEHPK3PXP')).toBe('JBSW Y3DP EHPK 3PXP')
    expect(groupSecret('ABCDEF')).toBe('ABCD EF')
  })

  it('ignores spaces that are already there', () => {
    expect(groupSecret('ABCD EFGH')).toBe('ABCD EFGH')
  })
})

describe('recoveryFileText', () => {
  it('lists the codes under what they are for', () => {
    const text = recoveryFileText({
      title: 'Syna recovery codes',
      account: 'Account: ada@example.com',
      created: 'Created: 1 Jan 2026',
      note: 'Each code works once.',
      codes: ['aaaa-bbbb-cccc-dddd', 'eeee-ffff-gggg-hhhh'],
    })
    expect(text.split('\n')).toEqual([
      'Syna recovery codes',
      '',
      'Account: ada@example.com',
      'Created: 1 Jan 2026',
      '',
      'Each code works once.',
      '',
      '1. aaaa-bbbb-cccc-dddd',
      '2. eeee-ffff-gggg-hhhh',
      '',
    ])
  })

  it('aligns the numbers of ten codes', () => {
    const codes = Array.from({ length: 10 }, (_, index) => `code-${index}`)
    const lines = recoveryFileText({ title: '', account: '', created: '', note: '', codes })
      .split('\n')
      .filter((line) => line.includes('code-'))
    expect(lines[0]).toBe(' 1. code-0')
    expect(lines[9]).toBe('10. code-9')
  })
})
