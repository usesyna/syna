import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type BotCommand = Schemas['ConversationCommandOut']

/** The commands of the bots in a conversation, for the composer. */
export function useBotCommands(conversationId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['messaging', 'commands', conversationId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/commands', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    enabled,
    staleTime: 60_000,
  })
}

/** Hands `/name arguments` to the bot that registered the command. Nothing is posted. */
export function invokeCommand(conversationId: string, text: string, threadRootId: string | null) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/commands', {
      params: { path: { conversation_id: conversationId } },
      body: { text, thread_root_id: threadRootId },
    }),
  )
}
