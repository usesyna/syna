import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useReadsWorkspace } from '@/api/hooks'

export type Bot = Schemas['BotOut']

export const botKeys = {
  list: (workspaceId: string) => ['bots', 'list', workspaceId] as const,
}

/** The bots of a workspace, active or not: every member sees who they are. */
export function useBots(workspaceId: string | undefined) {
  return useQuery({
    queryKey: botKeys.list(workspaceId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/bots', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      ),
    // A guest may not list them: names then fall back to the plain label.
    enabled: useReadsWorkspace(workspaceId),
    staleTime: 5 * 60_000,
    retry: false,
  })
}

// --- Administration ---------------------------------------------------------

export type BotTokenCreated = Schemas['BotTokenCreated']
export type BotToken = Schemas['BotTokenOut']
export type BotEvents = Schemas['BotEventsOut']
export type BotDelivery = Schemas['BotDeliveryOut']
export type Webhook = Schemas['IncomingWebhookOut']
export type WebhookCreated = Schemas['IncomingWebhookCreated']
export type WebhookDelivery = Schemas['IncomingWebhookDeliveryOut']

export const botDetailKeys = {
  tokens: (botId: string) => ['bots', botId, 'tokens'] as const,
  events: (botId: string) => ['bots', botId, 'events'] as const,
  deliveries: (botId: string) => ['bots', botId, 'deliveries'] as const,
  conversations: (botId: string) => ['bots', botId, 'conversations'] as const,
  conversationBots: (conversationId: string) => ['bots', 'in', conversationId] as const,
  webhooks: (conversationId: string) => ['webhooks', conversationId] as const,
  webhookDeliveries: (webhookId: string) => ['webhooks', 'deliveries', webhookId] as const,
}

/** The events a bot's address receives: fixed by the server, shown to the admin as they are. */
export const FORWARDED_EVENTS = [
  'message.created',
  'message.updated',
  'message.deleted',
  'reaction.added',
  'reaction.removed',
  'membership.added',
  'membership.removed',
  'bot.added',
  'bot.removed',
  'command.invoked',
] as const

function refreshBots(queryClient: QueryClient, workspaceId: string) {
  return queryClient.invalidateQueries({ queryKey: botKeys.list(workspaceId) })
}

export function useCreateBot(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['BotCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/bots', {
          params: { path: { workspace_id: workspaceId } },
          body,
        }),
      ),
    onSuccess: () => refreshBots(queryClient, workspaceId),
  })
}

export function useUpdateBot(workspaceId: string, botId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['BotUpdate']) =>
      unwrap(api.PATCH('/api/v1/bots/{bot_id}', { params: { path: { bot_id: botId } }, body })),
    onSuccess: () => refreshBots(queryClient, workspaceId),
  })
}

export function useSetBotActive(workspaceId: string, botId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (active: boolean) => {
      const options = { params: { path: { bot_id: botId } } }
      return unwrap(
        active
          ? api.POST('/api/v1/bots/{bot_id}/reactivate', options)
          : api.POST('/api/v1/bots/{bot_id}/deactivate', options),
      )
    },
    onSuccess: () => refreshBots(queryClient, workspaceId),
  })
}

export function useBotTokens(botId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: botDetailKeys.tokens(botId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/bots/{bot_id}/tokens', { params: { path: { bot_id: botId } } })),
  })
}

export function useBotEvents(botId: string) {
  return useQuery({
    queryKey: botDetailKeys.events(botId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/bots/{bot_id}/events', { params: { path: { bot_id: botId } } })),
  })
}

export function useBotDeliveries(botId: string, enabled: boolean) {
  return useQuery({
    queryKey: botDetailKeys.deliveries(botId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/bots/{bot_id}/deliveries', { params: { path: { bot_id: botId } } })),
    enabled,
  })
}

export function useBotConversations(botId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: botDetailKeys.conversations(botId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/bots/{bot_id}/conversations', { params: { path: { bot_id: botId } } }),
      ),
  })
}

/** The bots in one conversation, as the people reading it may know them. */
export function useConversationBots(conversationId: string, enabled = true) {
  return useQuery({
    queryKey: botDetailKeys.conversationBots(conversationId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/bots', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    enabled,
  })
}

/** Runs a call on a bot and refreshes what it changes. */
export function useBotAction<V, R>(
  botId: string,
  run: (variables: V) => Promise<R>,
  refresh: ('tokens' | 'events' | 'deliveries' | 'conversations')[],
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: run,
    onSuccess: () =>
      Promise.all(
        refresh.map((key) =>
          queryClient.invalidateQueries({ queryKey: botDetailKeys[key](botId) }),
        ),
      ),
  })
}

export const callCreateToken = (botId: string, body: Schemas['BotTokenCreate']) =>
  unwrap(api.POST('/api/v1/bots/{bot_id}/tokens', { params: { path: { bot_id: botId } }, body }))

export const callRotateToken = (botId: string, tokenId: string) =>
  unwrap(
    api.POST('/api/v1/bots/{bot_id}/tokens/{token_id}/rotate', {
      params: { path: { bot_id: botId, token_id: tokenId } },
    }),
  )

export const callRevokeToken = (botId: string, tokenId: string) =>
  unwrap(
    api.DELETE('/api/v1/bots/{bot_id}/tokens/{token_id}', {
      params: { path: { bot_id: botId, token_id: tokenId } },
    }),
  )

export const callSetEvents = (botId: string, url: string) =>
  unwrap(
    api.PUT('/api/v1/bots/{bot_id}/events', { params: { path: { bot_id: botId } }, body: { url } }),
  )

export const callTurnOffEvents = (botId: string) =>
  unwrap(api.DELETE('/api/v1/bots/{bot_id}/events', { params: { path: { bot_id: botId } } }))

export const callRotateEventsSecret = (botId: string) =>
  unwrap(api.POST('/api/v1/bots/{bot_id}/events/secret', { params: { path: { bot_id: botId } } }))

export const callResumeEvents = (botId: string) =>
  unwrap(api.POST('/api/v1/bots/{bot_id}/events/resume', { params: { path: { bot_id: botId } } }))

export const callTestEvents = (botId: string) =>
  unwrap(api.POST('/api/v1/bots/{bot_id}/events/test', { params: { path: { bot_id: botId } } }))

export const callAddToConversation = (botId: string, conversationId: string) =>
  unwrap(
    api.PUT('/api/v1/conversations/{conversation_id}/bots/{bot_id}', {
      params: { path: { conversation_id: conversationId, bot_id: botId } },
    }),
  )

export const callRemoveFromConversation = (botId: string, conversationId: string) =>
  unwrap(
    api.DELETE('/api/v1/conversations/{conversation_id}/bots/{bot_id}', {
      params: { path: { conversation_id: conversationId, bot_id: botId } },
    }),
  )

// --- Incoming webhooks of a channel -----------------------------------------

export function useWebhooks(conversationId: string, enabled = true) {
  return useQuery({
    queryKey: botDetailKeys.webhooks(conversationId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/webhooks', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    enabled,
  })
}

export function useWebhookDeliveries(webhookId: string, enabled: boolean) {
  return useQuery({
    queryKey: botDetailKeys.webhookDeliveries(webhookId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/webhooks/{webhook_id}/deliveries', {
          params: { path: { webhook_id: webhookId } },
        }),
      ),
    enabled,
  })
}

export const callCreateWebhook = (conversationId: string, body: Schemas['IncomingWebhookCreate']) =>
  unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/webhooks', {
      params: { path: { conversation_id: conversationId } },
      body,
    }),
  )

export const callRevokeWebhook = (webhookId: string) =>
  unwrap(
    api.DELETE('/api/v1/webhooks/{webhook_id}', { params: { path: { webhook_id: webhookId } } }),
  )

export const callPauseWebhook = (webhookId: string, paused: boolean) =>
  unwrap(
    api.PATCH('/api/v1/webhooks/{webhook_id}', {
      params: { path: { webhook_id: webhookId } },
      body: { paused },
    }),
  )

export const callRotateWebhookSecret = (webhookId: string) =>
  unwrap(
    api.POST('/api/v1/webhooks/{webhook_id}/secret', {
      params: { path: { webhook_id: webhookId } },
    }),
  )
