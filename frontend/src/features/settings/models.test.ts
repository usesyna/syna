import { describe, expect, it } from 'vitest'
import { fillDays, humanizeFeature, niceMax, testProblem } from './models'

describe('testProblem', () => {
  it('recognises the gateway sentences', () => {
    expect(testProblem('No model is configured for chat')).toBe('notConfigured')
    expect(testProblem('The chat model of this workspace has no API key')).toBe('noKey')
    expect(testProblem('The provider cannot be reached')).toBe('unreachable')
    expect(testProblem('The provider rejected the API key')).toBe('badKey')
    expect(testProblem('The provider returned an error (500): boom')).toBe('other')
    expect(testProblem(null)).toBe('other')
  })
})

describe('fillDays', () => {
  it('adds the days without calls', () => {
    const days = fillDays(
      [
        {
          day: '2026-11-02',
          calls: 3,
          input_tokens: 10,
          output_tokens: 5,
          cost_usd: 0.1,
          unpriced_calls: 0,
        },
      ],
      '2026-11-01T09:30:00Z',
      new Date('2026-11-03T08:00:00Z'),
    )
    expect(days.map((day) => [day.day, day.calls])).toEqual([
      ['2026-11-01', 0],
      ['2026-11-02', 3],
      ['2026-11-03', 0],
    ])
  })
})

describe('niceMax', () => {
  it('rounds up to 1, 2 or 5 times a power of ten', () => {
    expect(niceMax(0)).toBe(1)
    expect(niceMax(7)).toBe(10)
    expect(niceMax(13)).toBe(20)
    expect(niceMax(420)).toBe(500)
  })
})

describe('humanizeFeature', () => {
  it('turns a code into words', () => {
    expect(humanizeFeature('memory.extract_facts')).toBe('Memory extract facts')
  })
})
