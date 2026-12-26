import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { SystemEvent, SystemNames } from './systemEvent'
import { systemSentence } from './systemEvent'

const names: SystemNames = {
  name: (id) => ({ ada: 'Ada Lovelace', grace: 'Grace Hopper' })[id ?? ''],
  level: (rank) => ({ 10: 'Internal', 30: 'Confidential' })[rank],
}

function event(overrides: Partial<SystemEvent>): SystemEvent {
  return {
    event: 'member.joined',
    actor_id: 'ada',
    user_id: 'ada',
    from: null,
    to: null,
    ...overrides,
  }
}

function sentence(item: SystemEvent, language = 'en'): string {
  return systemSentence(item, names, i18n.getFixedT(language, 'conversations'))
}

describe('systemSentence', () => {
  it('says who joined and who left', () => {
    expect(sentence(event({ event: 'member.joined' }))).toBe('Ada Lovelace joined')
    expect(sentence(event({ event: 'member.left' }))).toBe('Ada Lovelace left')
  })

  it('says who added or removed whom', () => {
    expect(sentence(event({ event: 'member.added', user_id: 'grace' }))).toBe(
      'Ada Lovelace added Grace Hopper',
    )
    expect(sentence(event({ event: 'member.removed', user_id: 'grace' }))).toBe(
      'Ada Lovelace removed Grace Hopper',
    )
  })

  it('says a rename without the names, which history does not keep', () => {
    expect(sentence(event({ event: 'conversation.renamed', user_id: null }))).toBe(
      'Ada Lovelace renamed the channel',
    )
  })

  it('names the levels of a level change', () => {
    expect(
      sentence(event({ event: 'conversation.level_changed', user_id: null, from: 10, to: 30 })),
    ).toBe('Ada Lovelace changed the level from Internal to Confidential')
  })

  it('says only that the level changed when a level is not known', () => {
    expect(
      sentence(event({ event: 'conversation.level_changed', user_id: null, from: 10, to: 99 })),
    ).toBe('Ada Lovelace changed the level')
  })

  it('says whether the channel became private or public', () => {
    const change = { event: 'conversation.visibility_changed', user_id: null } as const
    expect(sentence(event({ ...change, from: 'public', to: 'private' }))).toBe(
      'Ada Lovelace made the channel private',
    )
    expect(sentence(event({ ...change, from: 'private', to: 'public' }))).toBe(
      'Ada Lovelace made the channel public',
    )
  })

  it('says for how long the messages of the channel are kept from now on', () => {
    const change = { event: 'conversation.retention_changed', user_id: null } as const
    expect(sentence(event({ ...change, from: null, to: 90 }))).toBe(
      'Ada Lovelace set messages here to be deleted after 90 days',
    )
    expect(sentence(event({ ...change, from: 90, to: null }))).toBe(
      'Ada Lovelace set messages here to be kept',
    )
    expect(sentence(event({ ...change, from: null, to: 90 }), 'it')).toBe(
      'Ada Lovelace ha deciso che qui i messaggi si eliminano dopo 90 giorni',
    )
  })

  it('names someone missing from the directory as a former member, and nobody as someone', () => {
    expect(sentence(event({ event: 'member.left', user_id: 'gone' }))).toBe('Former member left')
    expect(sentence(event({ event: 'conversation.renamed', actor_id: null }))).toBe(
      'Someone renamed the channel',
    )
  })

  it('reads in Italian without a gendered form', () => {
    expect(sentence(event({ event: 'member.joined' }), 'it')).toBe('Ada Lovelace è nel canale')
    expect(sentence(event({ event: 'member.left' }), 'it')).toBe(
      'Ada Lovelace ha lasciato la conversazione',
    )
    expect(sentence(event({ event: 'member.added', user_id: 'grace' }), 'it')).toBe(
      'Ada Lovelace ha aggiunto Grace Hopper',
    )
    expect(
      sentence(
        event({ event: 'conversation.level_changed', user_id: null, from: 10, to: 30 }),
        'it',
      ),
    ).toBe('Ada Lovelace ha cambiato il livello da Internal a Confidential')
    expect(sentence(event({ event: 'conversation.visibility_changed', to: 'private' }), 'it')).toBe(
      'Ada Lovelace ha reso privato il canale',
    )
  })
})
