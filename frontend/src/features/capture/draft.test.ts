import { describe, expect, it } from 'vitest'
import { captureName, hasContent, hostOf, toBody } from './draft'

const empty = { url: '', title: '', text: '', note: '' }

describe('hasContent', () => {
  it('needs one field with something in it', () => {
    expect(hasContent(empty)).toBe(false)
    expect(hasContent({ ...empty, note: '   ' })).toBe(false)
    expect(hasContent({ ...empty, note: 'remember this' })).toBe(true)
  })
})

describe('toBody', () => {
  it('leaves blank fields out', () => {
    expect(toBody({ ...empty, title: ' A title ', note: '' })).toEqual({ title: 'A title' })
  })

  it('gives a bare address its scheme and keeps a full one', () => {
    expect(toBody({ ...empty, url: 'example.com/a' }).url).toBe('https://example.com/a')
    expect(toBody({ ...empty, url: ' http://example.com ' }).url).toBe('http://example.com')
  })
})

describe('hostOf', () => {
  it('names the site of a link', () => {
    expect(hostOf('https://www.example.com/a/b?c=1')).toBe('example.com')
    expect(hostOf('not a link')).toBeNull()
    expect(hostOf(null)).toBeNull()
  })
})

describe('captureName', () => {
  const base = { title: null, page_title: null, url: null, excerpt: '', note: null, files: [] }
  it('prefers the title, then the page title, then the site', () => {
    expect(captureName({ ...base, title: 'Mine', page_title: 'Theirs' })).toBe('Mine')
    expect(captureName({ ...base, page_title: 'Theirs' })).toBe('Theirs')
    expect(captureName({ ...base, url: 'https://www.example.com/x' })).toBe('example.com')
  })

  it('falls back to the start of the text', () => {
    expect(captureName({ ...base, excerpt: 'Some words worth keeping' })).toBe(
      'Some words worth keeping',
    )
  })

  it('falls back to the note, then to the first file', () => {
    const files = [{ id: '1', name: 'van.png', content_type: 'image/png', size_bytes: 1 }]
    expect(captureName({ ...base, note: 'At the depot\nMore', files })).toBe('At the depot')
    expect(captureName({ ...base, files })).toBe('van.png')
  })
})
