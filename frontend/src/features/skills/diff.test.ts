import { describe, expect, it } from 'vitest'
import { parseDiff, plainRows } from './diff'

describe('parseDiff', () => {
  it('numbers both sides and keeps the lines left out between hunks as gaps', () => {
    const diff = [
      '--- a/scripts/check.py',
      '+++ b/scripts/check.py',
      '@@ -4,3 +4,4 @@',
      ' import re',
      '-import os',
      '+import sys',
      '+import json',
      ' ',
      '@@ -20,2 +21,2 @@',
      ' def main():',
      '-    return 1',
      '+    return 0',
      '',
    ].join('\n')
    expect(parseDiff(diff)).toEqual([
      { kind: 'gap', lines: 3 },
      { kind: 'context', old: 4, new: 4, text: 'import re' },
      { kind: 'del', old: 5, new: null, text: 'import os' },
      { kind: 'add', old: null, new: 5, text: 'import sys' },
      { kind: 'add', old: null, new: 6, text: 'import json' },
      { kind: 'context', old: 6, new: 7, text: '' },
      { kind: 'gap', lines: 13 },
      { kind: 'context', old: 20, new: 21, text: 'def main():' },
      { kind: 'del', old: 21, new: null, text: '    return 1' },
      { kind: 'add', old: null, new: 22, text: '    return 0' },
    ])
  })

  it('reads a new file from its first line, without a gap', () => {
    const rows = parseDiff('--- a/x\n+++ b/x\n@@ -0,0 +1,2 @@\n+one\n+two\n')
    expect(rows).toEqual([
      { kind: 'add', old: null, new: 1, text: 'one' },
      { kind: 'add', old: null, new: 2, text: 'two' },
    ])
  })

  it('skips the marker of a missing newline at the end', () => {
    const rows = parseDiff('@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n')
    expect(rows.map((row) => row.kind)).toEqual(['del', 'add'])
  })

  it('has nothing for an unchanged file', () => {
    expect(parseDiff('')).toEqual([])
  })
})

describe('plainRows', () => {
  it('numbers every line of a file once', () => {
    expect(plainRows('a\nb\n')).toEqual([
      { kind: 'context', old: 1, new: 1, text: 'a' },
      { kind: 'context', old: 2, new: 2, text: 'b' },
    ])
  })
})
