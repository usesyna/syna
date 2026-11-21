import i18n from 'i18next'
import { describe, expect, it } from 'vitest'
import { shapeOf, tokenReview, tokenSentence } from './tokenSentence'
import type { TokenShape } from './tokenSentence'

const en = i18n.getFixedT('en', 'account')
const it_ = i18n.getFixedT('it', 'account')

const base: TokenShape = {
  readOnly: true,
  workspace: 'Acme',
  projects: null,
  level: null,
  conversations: false,
}

describe('tokenSentence', () => {
  it('says what a plain read-only token reaches', () => {
    expect(tokenSentence(base, en, 'en')).toBe(
      "Reads in Acme. Can't change anything. No conversations.",
    )
  })

  it('names the projects and the highest level', () => {
    const shape = { ...base, projects: ['Atlas', 'Orbit'], projectCount: 2, level: 'Internal' }
    expect(tokenSentence(shape, en, 'en')).toBe(
      "Reads in Acme, only the projects Atlas and Orbit, up to Internal. Can't change anything. No conversations.",
    )
  })

  it('describes the scope without counting projects the person cannot read', () => {
    const shape = { ...base, projects: [], projectCount: 1 }
    expect(tokenSentence(shape, en, 'en')).toContain('only selected projects')
  })

  it('tells a token that writes and reads conversations, across every workspace', () => {
    const shape = { ...base, readOnly: false, workspace: null, conversations: true }
    expect(tokenSentence(shape, en, 'en')).toBe(
      'Reads and writes across all your workspaces. Includes your conversations.',
    )
  })

  it('speaks Italian', () => {
    const shape = { ...base, projects: ['Atlas'], projectCount: 1 }
    expect(tokenSentence(shape, it_, 'it')).toBe(
      'Legge in Acme, solo il progetto Atlas. Non può modificare nulla. Nessuna conversazione.',
    )
  })
})

describe('shapeOf', () => {
  const token = {
    read_only: true,
    workspace_id: 'w1',
    project_ids: ['p1', 'gone'],
    max_level_rank: 10,
    include_conversations: false,
  }

  it('resolves names and keeps the count of projects it cannot name', () => {
    const shape = shapeOf(
      token,
      { workspaceName: 'Acme', projects: [{ id: 'p1', name: 'Atlas' }], levelName: 'Internal' },
      'a workspace you left',
    )
    expect(shape).toMatchObject({
      workspace: 'Acme',
      projects: ['Atlas'],
      projectCount: 2,
      level: 'Internal',
    })
  })

  it('falls back to the rank and to a calm name for a workspace that is gone', () => {
    const shape = shapeOf({ ...token, project_ids: null }, {}, 'a workspace you left')
    expect(shape).toMatchObject({ workspace: 'a workspace you left', projects: null, level: '10' })
  })

  it('reaches every workspace without a workspace id', () => {
    expect(
      shapeOf({ ...token, workspace_id: null, project_ids: null }, {}, 'x').workspace,
    ).toBeNull()
  })
})

describe('tokenReview', () => {
  const keys = (lines: { key: string }[]) => lines.map((line) => line.key)

  it('lists what a narrow read-only token can and cannot do', () => {
    const review = tokenReview(
      { ...base, projects: ['Atlas'], projectCount: 1, level: 'Internal' },
      'Atlas',
    )
    expect(keys(review.can)).toEqual(['can.readIn', 'can.onlyProjects', 'can.ask'])
    expect(keys(review.cannot)).toEqual([
      'cannot.beyondYou',
      'cannot.admin',
      'cannot.changeAnything',
      'cannot.otherWorkspaces',
      'cannot.aboveLevel',
      'cannot.conversations',
    ])
  })

  it('adds writing and conversations when they are on, and drops what no longer holds', () => {
    const review = tokenReview(
      { ...base, readOnly: false, workspace: null, conversations: true },
      '',
    )
    expect(keys(review.can)).toEqual([
      'can.readEverywhere',
      'can.ask',
      'can.write',
      'can.conversations',
    ])
    expect(keys(review.cannot)).toEqual([
      'cannot.beyondYou',
      'cannot.manage',
      'cannot.deleteOrShare',
    ])
  })

  it('says an agent cannot see members unless it reads conversations, and never change protections', () => {
    expect(keys(tokenReview(base, '').cannot)).toContain('cannot.admin')
    expect(keys(tokenReview({ ...base, conversations: true }, '').cannot)).toContain(
      'cannot.manage',
    )
  })
})
