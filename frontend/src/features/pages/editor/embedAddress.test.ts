import { describe, expect, it } from 'vitest'
import { embedAddress, webAddress } from './embedAddress'

describe('embedAddress', () => {
  it.each([
    [
      'https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s',
      'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=42',
    ],
    ['https://youtu.be/dQw4w9WgXcQ', 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ'],
    ['https://vimeo.com/123456789', 'https://player.vimeo.com/video/123456789'],
    [
      'https://drive.google.com/file/d/abc-1/view?usp=sharing',
      'https://drive.google.com/file/d/abc-1/preview',
    ],
    [
      'https://docs.google.com/document/d/abc/edit',
      'https://docs.google.com/document/d/abc/preview',
    ],
    [
      'https://www.google.com/maps/place/Mole+Antonelliana/@45.06,7.69,17z',
      'https://www.google.com/maps?q=Mole%20Antonelliana&output=embed',
    ],
    [
      'https://www.figma.com/design/xyz/App',
      'https://www.figma.com/embed?embed_host=syna&url=https%3A%2F%2Fwww.figma.com%2Fdesign%2Fxyz%2FApp',
    ],
  ])('shows %s', (link, address) => {
    expect(embedAddress(link)).toBe(address)
  })

  it.each([
    'https://example.org/page',
    'http://youtu.be/dQw4w9WgXcQ',
    'https://youtube.com.evil.org/watch?v=dQw4w9WgXcQ',
    'https://user:pass@youtu.be/dQw4w9WgXcQ',
    'javascript:alert(1)',
    '/api/v1/attachments/1/content',
    'not a link',
  ])('does not put %s in a frame', (link) => {
    expect(embedAddress(link)).toBeNull()
  })
})

describe('webAddress', () => {
  it('completes a link and refuses what is not one', () => {
    expect(webAddress(' example.org/a ')).toBe('https://example.org/a')
    expect(webAddress('http://example.org')).toBeNull()
    expect(webAddress('javascript:alert(1)')).toBeNull()
    expect(webAddress('two words')).toBeNull()
  })
})
