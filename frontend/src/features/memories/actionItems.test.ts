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
  const parts = aroundActionItems(body, 2)
  expect(parts?.before).toContain('## Summary')
  expect(parts?.before).toContain('### Action items')
  expect(parts?.before).not.toContain('Fix the export')
  expect(parts?.after).toContain('### Notes of the section')
  expect(parts?.after).not.toContain('Still in the section')
  expect(parts?.after).toContain('## Transcript')
  expect(parts?.after).toContain('Said out loud')
})

it('keeps the whole text when the section is the last one', () => {
  expect(aroundActionItems('Intro\n\n## Action items\n- [ ] One', 1)).toEqual({
    before: 'Intro\n',
    after: '',
  })
})

it('finds nothing in a text without the section', () => {
  expect(aroundActionItems('## Summary\nText', 1)).toBeNull()
})

it('replaces an item with the lines that go on with it, and keeps a note of its own', () => {
  const parts = aroundActionItems(
    '## Action items\n- [ ] One\nlonger words of one.\n- [x] Two\n\nA note.\n## Next',
    2,
  )
  expect(parts?.after).toBe('\nA note.\n## Next')
})

it('keeps the items the server did not propose', () => {
  const parts = aroundActionItems('## Action items\n- [ ] One\n- [ ] Two\n- [ ] Three', 2)
  expect(parts?.after).toBe('- [ ] Three')
})

it('does not look for the section inside the transcript', () => {
  expect(aroundActionItems('## Transcript\n\n## Action items\n- [ ] Said out loud', 1)).toBeNull()
})
