import { describe, expect, it } from 'vitest'
import { crc32, zipFiles } from './zip'

async function bytes(blob: Blob): Promise<Uint8Array> {
  return new Uint8Array(await blob.arrayBuffer())
}

describe('crc32', () => {
  it('matches the reference value', () => {
    expect(crc32(new TextEncoder().encode('123456789'))).toBe(0xcbf43926)
  })
})

describe('zipFiles', () => {
  it('stores each file under its path, with a directory that counts them', async () => {
    const zip = await bytes(
      zipFiles(
        [
          { path: 'release-notes/SKILL.md', content: '---\nname: release-notes\n---\n' },
          { path: 'release-notes/scripts/check.py', content: 'print("è")\n' },
        ],
        new Date(2026, 11, 7, 10, 30),
      ),
    )
    const view = new DataView(zip.buffer)
    expect(view.getUint32(0, true)).toBe(0x04034b50)
    const end = zip.length - 22
    expect(view.getUint32(end, true)).toBe(0x06054b50)
    expect(view.getUint16(end + 10, true)).toBe(2)
    const text = new TextDecoder().decode(zip)
    expect(text).toContain('release-notes/SKILL.md')
    expect(text).toContain('release-notes/scripts/check.py')
    expect(text).toContain('print("è")')
    // The central directory starts where the end record says it does.
    const directory = view.getUint32(end + 16, true)
    expect(view.getUint32(directory, true)).toBe(0x02014b50)
  })
})
