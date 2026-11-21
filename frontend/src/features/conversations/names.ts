import { useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { conversationKeys, findListed } from './api'
import type { Conversation } from './api'
import type { PeopleDirectory } from './people'

/** The other people of a direct or group conversation. */
export function othersOf(conversation: Conversation, me: string): string[] {
  return (conversation.participant_ids ?? []).filter((id) => id !== me)
}

export function sharesConversationWorkspace(
  conversation: Conversation,
  workspaceId: string,
  peers: string[],
  hasMember: (id: string) => boolean | undefined,
): boolean {
  return conversation.workspace_id === workspaceId || (peers.length > 0 && peers.every(hasMember))
}

/** The one other person of a direct conversation, whose face stands for it. */
export function peerOf(conversation: Conversation, me: string): string | undefined {
  const others = othersOf(conversation, me)
  return others.length === 1 ? others[0] : undefined
}

/**
 * What a conversation is called: a channel by its name, a direct conversation
 * by the people in it, the person's own one as their notes.
 */
export function conversationTitle(
  conversation: Conversation,
  people: Pick<PeopleDirectory, 'me' | 'name'>,
  t: TFunction<'conversations'>,
): string {
  if (conversation.kind === 'channel') return conversation.name ?? ''
  const others = othersOf(conversation, people.me)
  if (others.length === 0) return t('direct.notes')
  // Listed outside its workspace, it brings the names of its people along.
  const listed = (id: string) => conversation.participants?.find((p) => p.user_id === id)?.name
  const names = others.map((id) => people.name(id) ?? listed(id) ?? t('people.someone'))
  return names.join(', ')
}

/** The name of a channel the person can see, from what is already loaded. */
export function useChannelName(conversationId: string): string | undefined {
  const queryClient = useQueryClient()
  const listed = findListed(queryClient, conversationId)
  if (listed?.name) return listed.name
  const one = queryClient.getQueryData<Conversation>(conversationKeys.one(conversationId))
  if (one?.name) return one.name
  for (const [, list] of queryClient.getQueriesData<Conversation[]>({
    queryKey: ['messaging', 'browse'],
  })) {
    const found = list?.find((item) => item.id === conversationId)
    if (found?.name) return found.name
  }
  return undefined
}
