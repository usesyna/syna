import type { TFunction } from 'i18next'
import type { Schemas } from '@/api/client'

export type SystemEvent = Schemas['SystemEventOut']

/** What a sentence about a conversation needs from the workspace: people and levels. */
export interface SystemNames {
  name: (userId: string | null | undefined) => string | undefined
  /** The name of a level by its rank, when the client knows it. */
  level: (rank: number) => string | undefined
}

/**
 * What happened to a conversation, as one sentence: "Ada Lovelace joined",
 * "Ada Lovelace made the channel private". Channel names are never kept in
 * a history, so a rename says only that it happened.
 */
export function systemSentence(
  event: SystemEvent,
  names: SystemNames,
  t: TFunction<'conversations'>,
): string {
  const person = (id: string | null) =>
    id ? (names.name(id) ?? t('people.formerMember')) : t('people.someone')
  const actor = person(event.actor_id)
  const name = person(event.user_id)
  switch (event.event) {
    case 'member.joined':
      return t('system.joined', { name })
    case 'member.left':
      return t('system.left', { name })
    case 'member.added':
      return t('system.added', { actor, name })
    case 'member.removed':
      return t('system.removed', { actor, name })
    case 'conversation.renamed':
      return t('system.renamed', { actor })
    case 'conversation.level_changed': {
      const from = levelOf(event.from, names)
      const to = levelOf(event.to, names)
      return from && to
        ? t('system.level', { actor, from, to })
        : t('system.levelChanged', { actor })
    }
    case 'conversation.visibility_changed':
      return event.to === 'private' ? t('system.private', { actor }) : t('system.public', { actor })
    case 'conversation.retention_changed':
      return event.to === null
        ? t('system.kept', { actor })
        : t('system.expires', { actor, count: Number(event.to) })
    default:
      return t('author.systemHelp')
  }
}

function levelOf(rank: string | number | null, names: SystemNames): string | undefined {
  if (rank === null || rank === '') return undefined
  const value = Number(rank)
  return Number.isFinite(value) ? names.level(value) : undefined
}
