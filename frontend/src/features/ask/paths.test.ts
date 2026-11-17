import { describe, expect, it } from 'vitest'
import { askPaths } from './paths'

describe('ask paths', () => {
  it('hands a question over to the ask screen', () => {
    expect(askPaths.question('acme', 'who owns "payroll" & taxes?')).toBe(
      '/w/acme/ask?q=who%20owns%20%22payroll%22%20%26%20taxes%3F',
    )
  })
})
