import { describe, expect, it } from 'vitest'
import { hasContent, linkify, mentionedUsers, normalize, readComposer, referenceChip } from './body'

describe('linkify', () => {
  it('turns web addresses into links, leaving the punctuation after them', () => {
    expect(linkify('See https://example.com/a, then go.')).toEqual([
      { type: 'text', text: 'See ', marks: [] },
      {
        type: 'text',
        text: 'https://example.com/a',
        marks: [{ type: 'link', attrs: { href: 'https://example.com/a' } }],
      },
      { type: 'text', text: ', then go.', marks: [] },
    ])
  })
})

describe('normalize', () => {
  it('joins text and trims the breaks and spaces around the whole', () => {
    expect(
      normalize([
        { type: 'hardBreak' },
        { type: 'text', text: '  Hello ', marks: [] },
        { type: 'text', text: 'there  ', marks: [] },
        { type: 'hardBreak' },
      ]),
    ).toEqual([{ type: 'text', text: 'Hello there', marks: [] }])
  })
})

describe('hasContent', () => {
  it('needs text or a reference', () => {
    expect(hasContent([{ type: 'text', text: '   ', marks: [] }])).toBe(false)
    expect(hasContent([{ type: 'userMention', attrs: { userId: 'u1' } }])).toBe(true)
  })
})

describe('readComposer', () => {
  it('reads text, line breaks and chips', () => {
    const root = document.createElement('div')
    root.append('Ask ', referenceChip('userMention', 'u1', 'Grace'), ' about it')
    root.append(document.createElement('br'))
    root.append('Thanks')
    const body = readComposer(root)
    expect(body).toEqual([
      { type: 'text', text: 'Ask ', marks: [] },
      { type: 'userMention', attrs: { userId: 'u1' } },
      { type: 'text', text: ' about it', marks: [] },
      { type: 'hardBreak' },
      { type: 'text', text: 'Thanks', marks: [] },
    ])
    expect(mentionedUsers(body)).toEqual(['u1'])
  })

  it('reads the lines a browser wraps in blocks', () => {
    const root = document.createElement('div')
    const second = document.createElement('div')
    second.textContent = 'two'
    root.append('one', second)
    expect(readComposer(root)).toEqual([
      { type: 'text', text: 'one', marks: [] },
      { type: 'hardBreak' },
      { type: 'text', text: 'two', marks: [] },
    ])
  })
})
