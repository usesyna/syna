import { describe, expect, it } from 'vitest'
import {
  itemLabel,
  matchesText,
  plainText,
  provenanceKind,
  retentionDays,
  sourceInfo,
} from './describe'

describe('plainText', () => {
  it('drops Markdown marks, links and tags but keeps the words', () => {
    expect(
      plainText('Rotate **every 90 days**. - Keys in `vault` [runbook](https://x.y) <b>x</b>'),
    ).toBe('Rotate every 90 days. Keys in vault runbook x')
  })
})

describe('itemLabel', () => {
  it('prefers the title and falls back to the start of the text', () => {
    expect(itemLabel({ title: '  Plan ', excerpt: 'body' })).toBe('Plan')
    expect(itemLabel({ title: null, excerpt: '# Hello *world*' })).toBe('Hello world')
    expect(itemLabel({ title: null, excerpt: 'a'.repeat(120) })).toHaveLength(80)
  })
})

describe('matchesText', () => {
  it('matches the title or the text, ignoring case', () => {
    const item = { title: 'Support hours', excerpt: 'From **December** on' }
    expect(matchesText(item, 'SUPPORT')).toBe(true)
    expect(matchesText(item, 'december')).toBe(true)
    expect(matchesText(item, 'okta')).toBe(false)
    expect(matchesText(item, '  ')).toBe(true)
  })
})

describe('provenanceKind', () => {
  const base = { kind: 'source', source_type: 'ingest', connection_id: null, origin: null }
  it('tells imports, notes, facts and mirrors apart', () => {
    expect(provenanceKind({ ...base, source_type: 'jira', connection_id: 'c' })).toBe('imported')
    expect(provenanceKind({ ...base, source_type: 'manual' })).toBe('written')
    expect(provenanceKind(base)).toBe('ingested')
    expect(provenanceKind({ ...base, kind: 'fact', origin: 'auto' })).toBe('extracted')
    expect(provenanceKind({ ...base, kind: 'fact', origin: 'manual' })).toBe('written')
    expect(provenanceKind({ ...base, kind: 'page' })).toBe('mirrored')
  })
})

describe('sourceInfo', () => {
  it('names products as they are and falls back for unknown sources', () => {
    expect(sourceInfo('jira').brand).toBe('Jira')
    expect(sourceInfo('manual').key).toBe('manual')
    expect(sourceInfo('something-new').key).toBe('other')
  })
})

describe('retentionDays', () => {
  it('is the gap between deletion and purge', () => {
    expect(
      retentionDays({ trashed_at: '2026-11-01T10:00:00Z', purge_at: '2026-12-01T10:00:00Z' }),
    ).toBe(30)
    expect(retentionDays({ trashed_at: null, purge_at: null })).toBeNull()
  })
})
