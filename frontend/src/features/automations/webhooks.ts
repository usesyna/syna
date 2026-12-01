/*
 * Outgoing webhooks: addresses outside Syna that rules send signed requests to.
 * Admins manage them; a rule picks one and the fields it sends.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'

export type Webhook = Schemas['AutomationWebhookOut']
export type WebhookDelivery = Schemas['AutomationWebhookDeliveryOut']
export type WebhookCreate = Schemas['AutomationWebhookCreate']
export type WebhookUpdate = Schemas['AutomationWebhookUpdate']
export type WebhookField = NonNullable<Schemas['RuleWebhookAction']['fields']>[number]

/** What a rule may send of an item besides its ids, in the order they are offered. */
export const WEBHOOK_FIELDS: readonly WebhookField[] = [
  'rule_name',
  'kind',
  'level_rank',
  'title',
  'url',
  'source_type',
  'item_type',
  'author_name',
  'occurred_at',
  'labels',
  'summary',
  'body',
]
/** What a row step may send besides its properties: a summary is written from every value. */
export const ROW_WEBHOOK_FIELDS: readonly WebhookField[] = WEBHOOK_FIELDS.filter(
  (field) => field !== 'summary',
)
/** Fields that carry what the item says, not what it is. */
export const CONTENT_FIELDS: readonly WebhookField[] = ['summary', 'body']

export const webhookKeys = {
  all: ['automations', 'webhooks'] as const,
  list: (workspaceId: string) => ['automations', 'webhooks', workspaceId] as const,
  deliveries: (webhookId: string) => ['automations', 'webhooks', 'deliveries', webhookId] as const,
}

/** The webhooks of the workspace: only admins can list them. */
export function useWebhooks(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: webhookKeys.list(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/automation-webhooks', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
  })
}

export function useWebhookDeliveries(webhookId: string, enabled = true) {
  return useQuery({
    queryKey: webhookKeys.deliveries(webhookId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/automation-webhooks/{webhook_id}/deliveries', {
          params: { path: { webhook_id: webhookId }, query: { limit: 50 } },
        }),
      ),
    enabled,
    refetchInterval: 15_000,
  })
}

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: webhookKeys.all })
}

export function createWebhook(workspaceId: string, body: WebhookCreate): Promise<Webhook> {
  return unwrap(
    api.POST('/api/v1/workspaces/{workspace_id}/automation-webhooks', {
      params: { path: { workspace_id: workspaceId } },
      body,
    }),
  )
}

export function updateWebhook(webhookId: string, body: WebhookUpdate): Promise<Webhook> {
  return unwrap(
    api.PATCH('/api/v1/automation-webhooks/{webhook_id}', {
      params: { path: { webhook_id: webhookId } },
      body,
    }),
  )
}

export function rotateWebhookSecret(webhookId: string): Promise<Webhook> {
  return unwrap(
    api.POST('/api/v1/automation-webhooks/{webhook_id}/secret', {
      params: { path: { webhook_id: webhookId } },
    }),
  )
}

/** A mutation of webhooks that refreshes them and their logs once it settles. */
export function useWebhookMutation<A, R>(call: (args: A) => Promise<R>) {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: call, onSettled: () => invalidate() })
}

export function useDeleteWebhook() {
  return useWebhookMutation((webhookId: string) =>
    unwrap(
      api.DELETE('/api/v1/automation-webhooks/{webhook_id}', {
        params: { path: { webhook_id: webhookId } },
      }),
    ),
  )
}

export function useResumeWebhook() {
  return useWebhookMutation((webhookId: string) =>
    unwrap(
      api.POST('/api/v1/automation-webhooks/{webhook_id}/resume', {
        params: { path: { webhook_id: webhookId } },
      }),
    ),
  )
}

export function useTestWebhook() {
  return useWebhookMutation((webhookId: string) =>
    unwrap(
      api.POST('/api/v1/automation-webhooks/{webhook_id}/test', {
        params: { path: { webhook_id: webhookId } },
      }),
    ),
  )
}

/** The host of an address, which is what the list shows: the path may carry a secret. */
export function hostOf(url: string): string {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

/** What went wrong with a webhook, said so that the admin knows what to do. */
export function webhookError(error: unknown, t: TFunction<'automations'>): string {
  if (isApiError(error)) {
    switch (error.code) {
      case 'automation_webhook.url_blocked':
        return t('webhooks.errors.urlBlocked')
      case 'automation_webhook.url_invalid':
        return t('webhooks.errors.urlInvalid')
      case 'automation_webhook.name_taken':
        return t('webhooks.errors.nameTaken')
      case 'automation_webhook.level_above_clearance':
        return t('webhooks.errors.levelAboveClearance')
      case 'automation_webhook.in_use':
        return t('webhooks.errors.inUse')
    }
  }
  return errorMessage(error)
}

/** What a webhook may send, said in a sentence: its level, its projects, never private content. */
export function useWebhookReach(workspace: Workspace) {
  const { t } = useTranslation('automations')
  const { t: tc } = useTranslation()
  const levels = useLevels(workspace.id).data ?? []
  const projects = useProjects(workspace.id).data ?? []
  return (webhook: Pick<Webhook, 'level_rank' | 'project_id'>) => {
    const level = levels.find((item) => item.rank === webhook.level_rank)
    const name = level ? levelName(level, tc) : String(webhook.level_rank)
    const project = projects.find((item) => item.id === webhook.project_id)
    return webhook.project_id
      ? t('webhooks.reachProject', { level: name, project: project?.name ?? t('unknown.project') })
      : t('webhooks.reachWorkspace', { level: name })
  }
}
