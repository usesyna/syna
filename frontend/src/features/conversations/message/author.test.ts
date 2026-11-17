import { describe, expect, it } from 'vitest'
import type { PeopleDirectory } from '../people'
import { authorOf, sameAuthor } from './author'

const people = {
  name: (id: string | null | undefined) => (id === 'ada' ? 'Ada Lovelace' : undefined),
  person: (id: string) => (id === 'guest-1' ? { role: 'guest' } : undefined),
  bot: (id: string | null | undefined) =>
    id === 'ci' ? { name: 'Build bot', avatar: '🤖' } : undefined,
} as unknown as PeopleDirectory

describe('authorOf', () => {
  it('names a person from the directory', () => {
    expect(
      authorOf({ author_id: 'ada', author_kind: 'person', integration: null }, people, '?'),
    ).toMatchObject({ kind: 'person', name: 'Ada Lovelace' })
  })

  it('marks a guest, and nobody else', () => {
    const guest = authorOf(
      { author_id: 'guest-1', author_kind: 'person', integration: null },
      people,
      '?',
    )
    expect(guest.guest).toBe(true)
    expect(
      authorOf({ author_id: 'ada', author_kind: 'person', integration: null }, people, '?').guest,
    ).toBe(false)
  })

  it('names a bot from its account and keeps its avatar', () => {
    expect(
      authorOf({ author_id: 'ci', author_kind: 'bot', integration: null }, people, '?'),
    ).toMatchObject({ kind: 'bot', name: 'Build bot', icon: '🤖' })
  })

  it('falls back to the unknown label when the bot is not listed', () => {
    expect(
      authorOf({ author_id: 'x', author_kind: 'bot', integration: null }, people, 'Someone').name,
    ).toBe('Someone')
  })

  it('uses the integration name and icon, which has no account', () => {
    expect(
      authorOf(
        {
          author_id: null,
          author_kind: 'integration',
          integration: { name: 'Deploys', icon: ':rocket:' },
        },
        people,
        '?',
      ),
    ).toMatchObject({ kind: 'integration', name: 'Deploys', icon: ':rocket:' })
  })

  it('signs assistant messages with the assistant name', () => {
    expect(
      authorOf({ author_id: null, author_kind: 'assistant', integration: null }, people, '?').name,
    ).toBe('Syna')
  })

  it('never names a system line after a former member', () => {
    expect(
      authorOf({ author_id: null, author_kind: 'system', integration: null }, people, '?'),
    ).toMatchObject({ kind: 'system', name: 'Syna', userId: null })
  })
})

describe('sameAuthor', () => {
  it('does not merge two integrations that have no account', () => {
    const a = {
      author_id: null,
      author_kind: 'integration',
      integration: { name: 'A', icon: '' },
    } as const
    const b = {
      author_id: null,
      author_kind: 'integration',
      integration: { name: 'B', icon: '' },
    } as const
    expect(sameAuthor(a, a)).toBe(true)
    expect(sameAuthor(a, b)).toBe(false)
  })

  it('does not merge a bot with a person', () => {
    expect(
      sameAuthor(
        { author_id: 'x', author_kind: 'bot', integration: null },
        { author_id: 'x', author_kind: 'person', integration: null },
      ),
    ).toBe(false)
  })
})
