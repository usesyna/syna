import { describe, expect, it } from 'vitest'
import { checkFiles, hasReadableText, kindOfName } from './limits'

const file = (name: string, size: number, lastModified = 1) =>
  new File([new Uint8Array(size)], name, { lastModified })

describe('checkFiles', () => {
  const limits = { maxFiles: 3, maxBytes: 100 }

  it('accepts files within the limits', () => {
    const { accepted, refused } = checkFiles([], [file('a.pdf', 10), file('b.md', 100)], limits)
    expect(accepted.map((item) => item.name)).toEqual(['a.pdf', 'b.md'])
    expect(refused).toEqual([])
  })

  it('refuses a file over the size, naming it', () => {
    const big = file('big.bin', 101)
    expect(checkFiles([], [big], limits).refused).toEqual([{ file: big, reason: 'tooLarge' }])
  })

  it('refuses a file already chosen, even when it comes twice in one go', () => {
    const first = file('a.pdf', 10)
    const { accepted, refused } = checkFiles(
      [first],
      [file('a.pdf', 10), file('c.pdf', 5), file('c.pdf', 5)],
      limits,
    )
    expect(accepted.map((item) => item.name)).toEqual(['c.pdf'])
    expect(refused.map((item) => item.reason)).toEqual(['duplicate', 'duplicate'])
  })

  it('keeps a file with the same name but another size', () => {
    expect(checkFiles([file('a.pdf', 10)], [file('a.pdf', 11)], limits).accepted).toHaveLength(1)
  })

  it('stops at the number of files allowed in one upload', () => {
    const chosen = [file('a', 1), file('b', 1)]
    const { accepted, refused } = checkFiles(chosen, [file('c', 1), file('d', 1)], limits)
    expect(accepted.map((item) => item.name)).toEqual(['c'])
    expect(refused).toMatchObject([{ reason: 'tooMany' }])
  })

  it('lets an empty file through: the server stores it', () => {
    expect(checkFiles([], [file('empty.txt', 0)], limits).accepted).toHaveLength(1)
  })
})

describe('kindOfName', () => {
  it('reads the kind from the extension, ignoring case', () => {
    expect(kindOfName('Report.PDF')).toBe('pdf')
    expect(kindOfName('notes.md')).toBe('markdown')
    expect(kindOfName('a.tar.gz')).toBe('other')
    expect(kindOfName('README')).toBe('other')
  })

  it('never takes a name for a property of an object', () => {
    for (const name of ['a.constructor', 'b.__proto__', 'c.toString', 'd.hasOwnProperty']) {
      expect(kindOfName(name)).toBe('other')
    }
  })

  it('knows which kinds have text to read', () => {
    expect(hasReadableText('docx')).toBe(true)
    expect(hasReadableText('image')).toBe(false)
  })
})
