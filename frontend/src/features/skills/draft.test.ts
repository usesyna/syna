import { describe, expect, it } from 'vitest'
import { changesBetween, looksLikeScript, validPath } from './draft'

const base = {
  name: 'Release notes',
  description: 'Use it when…',
  body: 'Run scripts/check.py',
  files: { 'scripts/check.py': 'print(1)\n', 'references/tone.md': 'Plain.' },
  images: [],
}

describe('changesBetween', () => {
  it('is null when nothing changed', () => {
    expect(changesBetween(base, { ...base, files: { ...base.files } })).toBeNull()
  })

  it('sends only what changed: fields, added or edited files, removed paths', () => {
    expect(
      changesBetween(base, {
        ...base,
        description: 'Use it when you write release notes.',
        files: { 'scripts/check.py': 'print(2)\n', 'templates/note.md': '# Note' },
      }),
    ).toEqual({
      description: 'Use it when you write release notes.',
      put_files: [
        { path: 'scripts/check.py', content: 'print(2)\n' },
        { path: 'templates/note.md', content: '# Note' },
      ],
      delete_paths: ['references/tone.md'],
    })
  })

  it('holds back an empty name, which the server refuses', () => {
    expect(changesBetween(base, { ...base, name: '  ' })).toBeNull()
  })
})

describe('looksLikeScript', () => {
  it('follows the rules of the server', () => {
    expect(looksLikeScript('scripts/readme.md', '')).toBe(true)
    expect(looksLikeScript('tools/run.sh', '')).toBe(true)
    expect(looksLikeScript('bin/run', '#!/bin/sh\n')).toBe(true)
    expect(looksLikeScript('references/tone.md', 'Plain.')).toBe(false)
  })
})

describe('validPath', () => {
  it('takes relative paths only', () => {
    expect(validPath('scripts/check.py')).toBe(true)
    expect(validPath('/etc/passwd')).toBe(false)
    expect(validPath('../up.md')).toBe(false)
    expect(validPath('a//b.md')).toBe(false)
    expect(validPath('SKILL.md')).toBe(false)
  })
})
