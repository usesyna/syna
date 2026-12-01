import { expect, it } from 'vitest'
import { aroundActionItems } from './actionItems'

const body = [
  'Meeting on 2026-11-23.',
  '',
  '## Summary',
  '',
  '### Action items',
  'not this one',
  '',
  '## Action items',
  '',
  '- [ ] Fix the export (Sara)',
  '### Notes of the section',
  '- [ ] Still in the section',
  '',
  '## Transcript',
  '',
  '**Sara** · 00:05',
  '## Action items',
  '- [ ] Said out loud',
].join('\n')

it('splits a meeting around its first level two Action items section', () => {
  const parts = aroundActionItems(body)
  expect(parts?.before).toContain('## Summary')
  expect(parts?.before).toContain('### Action items')
  expect(parts?.before).not.toContain('Fix the export')
  expect(parts?.after.startsWith('## Transcript')).toBe(true)
  expect(parts?.after).toContain('Said out loud')
})

it('keeps the whole text when the section is the last one', () => {
  expect(aroundActionItems('Intro\n\n## Action items\n- [ ] One')).toEqual({
    before: 'Intro\n',
    after: '',
  })
})

it('finds nothing in a text without the section', () => {
  expect(aroundActionItems('## Summary\nText')).toBeNull()
})
