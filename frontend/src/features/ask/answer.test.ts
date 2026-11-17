import { describe, expect, it } from 'vitest'
import { blocks, citedNumbers, plainAnswer, segments } from './answer'
import type { AskSource } from './api'

describe('segments', () => {
  it('splits text and citations, dropping the space before a citation', () => {
    expect(segments('Releases ship on Tuesdays [1]. Hotfixes any day [2, 3].')).toEqual([
      { text: 'Releases ship on Tuesdays' },
      { cite: [1] },
      { text: '. Hotfixes any day' },
      { cite: [2, 3] },
      { text: '.' },
    ])
  })

  it('keeps text without citations as it is', () => {
    expect(segments('Just text')).toEqual([{ text: 'Just text' }])
  })
})

describe('blocks', () => {
  it('reads paragraphs and lists', () => {
    const result = blocks('First [1].\n\n- one [2]\n- two\n\n1. step\n2. next')
    expect(result.map((block) => block.kind)).toEqual([
      'paragraph',
      'bullet',
      'bullet',
      'number',
      'number',
    ])
    expect(result[1]?.segments).toEqual([{ text: 'one' }, { cite: [2] }])
  })
})

describe('citedNumbers', () => {
  it('lists each number once, in order', () => {
    expect(citedNumbers('a [2] b [1, 2] c [3]')).toEqual([2, 1, 3])
  })
})

describe('plainAnswer', () => {
  const source = (number: number, title: string): AskSource =>
    ({ state: 'available', number, title }) as AskSource
  it('appends the numbered sources with their links', () => {
    const text = plainAnswer(
      'Tuesdays [1].',
      [source(1, 'Release process'), { state: 'restricted' } as AskSource],
      () => 'https://syna.example/x',
      { sources: 'Sources', untitled: 'Untitled' },
    )
    expect(text).toBe('Tuesdays [1].\n\nSources\n[1] Release process https://syna.example/x')
  })
})
