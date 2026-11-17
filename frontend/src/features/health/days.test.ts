import { describe, expect, it } from 'vitest'
import { validDays } from './days'

describe('validDays', () => {
  it('accepts whole numbers from one day to ten years', () => {
    expect(validDays('1')).toBe(1)
    expect(validDays(' 180 ')).toBe(180)
    expect(validDays('3650')).toBe(3650)
  })

  it('refuses anything else', () => {
    for (const text of ['', '0', '3651', '12.5', '-3', 'abc', '1e3']) {
      expect(validDays(text)).toBeNull()
    }
  })
})
