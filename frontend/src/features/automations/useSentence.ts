import { useQueries } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { isAdminRole, useLevels, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { conversationKeys, fetchConversation } from '@/features/conversations/api'
import { useSourceName } from '@/features/memories/marks'
import { pageKeys } from '@/features/pages/api'
import { useMembers } from '@/features/people/api'
import { useConnections } from '@/features/sources/api'
import type { FrequencyDraft } from './frequency'
import { messageTriggerChannelId } from './frequency'
import type { SentenceContext } from './sentence'
import { useWebhooks } from './webhooks'

/** The pages a rule names by id. */
function pageIds(rules: FrequencyDraft[], frequency: boolean): string[] {
  const ids = new Set<string>()
  for (const rule of rules) {
    if (rule.trigger.type === 'page' && rule.trigger.page_id) ids.add(rule.trigger.page_id)
    if ('page_id' in rule.action && rule.action.page_id) ids.add(rule.action.page_id)
    if (frequency && rule.action.type === 'database_action') ids.add(rule.action.database_id)
  }
  return [...ids]
}

/** The channels a rule reads from or posts in. */
function channelIds(rules: FrequencyDraft[], frequency: boolean): string[] {
  const ids = new Set<string>()
  for (const rule of rules) {
    if ('conversation_id' in rule.action && rule.action.conversation_id) {
      ids.add(rule.action.conversation_id)
    }
    if (!frequency) continue
    if (rule.action.type === 'database_action') {
      for (const step of rule.action.steps ?? []) {
        if (step.type === 'notify' && step.conversation_id) ids.add(step.conversation_id)
      }
    }
    const channel = messageTriggerChannelId(rule)
    if (channel) ids.add(channel)
  }
  return [...ids]
}

function usesWebhook(action: FrequencyDraft['action']): boolean {
  return (
    action.type === 'webhook' ||
    (action.type === 'database_action' &&
      (action.steps ?? []).some((step) => step.type === 'webhook'))
  )
}

/** Everything the sentences of these rules name, resolved for the reader. */
export function useSentenceContext(
  workspace: Workspace,
  rules: FrequencyDraft[],
  { frequency = false }: { frequency?: boolean } = {},
): SentenceContext {
  const { t, i18n } = useTranslation('automations')
  const { t: tCommon } = useTranslation()
  const { t: tPages } = useTranslation('pages')
  const me = useMe().data
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data ?? []
  const connections = useConnections(workspace.id).data ?? []
  // Only admins list webhooks: others read "a webhook".
  const webhooks =
    useWebhooks(
      workspace.id,
      isAdminRole(workspace.role) && rules.some((rule) => usesWebhook(rule.action)),
    ).data ?? []
  const sourceName = useSourceName()
  const pages = useQueries({
    queries: pageIds(rules, frequency).map((id) => ({
      queryKey: pageKeys.page(id),
      queryFn: () =>
        unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } })),
      retry: false,
      staleTime: 60_000,
    })),
  })
  const channels = useQueries({
    queries: channelIds(rules, frequency).map((id) => ({
      queryKey: conversationKeys.one(id),
      queryFn: () => fetchConversation(id),
      retry: false,
      staleTime: 60_000,
    })),
  })
  return {
    t,
    language: i18n.resolvedLanguage ?? 'en',
    projectName: (id) => projects.find((project) => project.id === id)?.name,
    connectionName: (id) => connections.find((connection) => connection.id === id)?.name,
    webhookName: (id) => webhooks.find((webhook) => webhook.id === id)?.name,
    levelName: (rank) => {
      const level = levels.find((item) => item.rank === rank)
      return level ? levelName(level, tCommon) : String(rank)
    },
    personName: (id) =>
      id === me?.user.id ? me.user.name : members.find((member) => member.user_id === id)?.name,
    pageTitle: (id) => {
      const page = pages.find((query) => query.data?.id === id)?.data
      return page ? page.title || tPages('untitled') : undefined
    },
    channelName: (id) =>
      channels.find((query) => query.data?.id === id && query.data.kind === 'channel')?.data
        ?.name ?? undefined,
    sourceName,
  }
}
