import { describe, expect, it } from 'vitest'
import { cleanSnippet, queryWords, titleParts } from './Snippet'

describe('cleanSnippet', () => {
  it('drops Markdown marks and keeps the text of links, with the matches in place', () => {
    const parts = [
      { text: 'rotate **every 90 days**. See the [runbook](https://example.com/', match: false },
      { text: 'keys', match: true },
      { text: ') for `', match: false },
      { text: 'keys', match: true },
      { text: '`.', match: false },
    ]
    expect(cleanSnippet(parts)).toEqual([
      { text: 'rotate every 90 days. See the runbook for ', match: false },
      { text: 'keys', match: true },
      { text: '.', match: false },
    ])
  })

  it('keeps a match inside the text of a link', () => {
    expect(
      cleanSnippet([
        { text: 'the [', match: false },
        { text: 'runbook', match: true },
        { text: '](https://x.test) é', match: false },
      ]),
    ).toEqual([
      { text: 'the ', match: false },
      { text: 'runbook', match: true },
      { text: ' é', match: false },
    ])
  })
})

describe('title highlighting', () => {
  it('ignores operators, quotes and accents', () => {
    expect(queryWords('"Perché" -azure or okta k')).toEqual(['perche', 'okta'])
    expect(titleParts('Okta è pronto', ['okta'])).toEqual([
      { text: 'Okta', match: true },
      { text: ' ', match: false },
      { text: 'è', match: false },
      { text: ' ', match: false },
      { text: 'pronto', match: false },
    ])
  })
})
