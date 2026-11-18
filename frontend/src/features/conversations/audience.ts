import type { TFunction } from 'i18next'
import { useMemo } from 'react'
import type { Level, Project } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import type { Conversation, Member } from './api'
import { othersOf } from './names'
import type { PeopleDirectory } from './people'

/**
 * Who can read a conversation, in plain words: "Everyone in Engineering up
 * to Internal", "Only its 4 members", "Only you and Ada".
 */
export function audienceSentence(
  conversation: Conversation,
  context: {
    project: Project | undefined
    level: Level | undefined
    memberCount: number | undefined
    people: Pick<PeopleDirectory, 'me' | 'name'>
  },
  t: TFunction<'conversations'>,
  tCommon: TFunction,
): string {
  if (conversation.kind !== 'channel') {
    const others = othersOf(conversation, context.people.me)
    if (others.length === 0) return t('audience.onlyYou')
    if (others.length === 1) {
      return t('audience.direct', {
        name: context.people.name(others[0]) ?? t('people.someone'),
      })
    }
    return t('audience.group', { count: others.length + 1 })
  }
  if (conversation.is_private) {
    return context.memberCount === undefined
      ? t('audience.privateUnknown')
      : t('audience.private', { count: context.memberCount })
  }
  // A guest is never told the project or the levels: say who reads it without naming them.
  if (!context.project || !context.level) return t('audience.channelUnnamed')
  const level = levelName(context.level, tCommon)
  return context.project.visibility === 'private'
    ? t('audience.privateProject', { project: context.project.name, level })
    : t('audience.public', { project: context.project.name, level })
}

/** Who can read the conversation, as far as the client knows: undefined when unknown. */
export type Readable = (userId: string) => boolean | undefined

/**
 * Whether a person can read the conversation, as far as this client knows,
 * to warn before mentioning someone the message will not reach.
 */
export function useReadable(
  conversation: Conversation,
  project: Project | undefined,
  members: Member[] | undefined,
  people: PeopleDirectory,
): Readable {
  return useMemo(() => {
    const memberIds = new Set(members?.map((member) => member.user_id))
    return (userId: string) => {
      if (conversation.kind !== 'channel') {
        return (conversation.participant_ids ?? []).includes(userId)
      }
      if (conversation.is_private) return members ? memberIds.has(userId) : undefined
      if (memberIds.has(userId)) return true
      const person = people.person(userId)
      if (!person) return undefined
      if (person.status !== 'active' || !person.account_active) return false
      if (person.clearance_rank < (conversation.level_rank ?? 0)) return false
      // Members of a private project are not listed here: who can read is not known.
      if (project?.visibility === 'private') {
        return person.role === 'owner' || person.role === 'admin' ? true : undefined
      }
      return true
    }
  }, [conversation, project, members, people])
}
