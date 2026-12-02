import type { TFunction } from 'i18next'
import type { PageRevision } from '../api'

/** How the server labels the versions agents write. */
const AGENT_LABEL = /^Written by an agent through MCP \((.+)\)$/
const ASSISTANT_LABEL = 'Written by Ask Syna, as confirmed by the person'

type RevisionWriter = Pick<
  PageRevision,
  'agent' | 'label' | 'created_by_id' | 'agent_token_id' | 'agent_client'
>

export function revisionWriter(revision: RevisionWriter) {
  if (!revision.agent) return null
  const userId = revision.created_by_id
  if (revision.agent === 'assistant') return { userId, assistant: true }
  if (revision.agent_token_id || revision.agent_client) {
    return { userId, tokenId: revision.agent_token_id, name: revision.agent_client }
  }
  // Versions saved before the agent was recorded name its client in their label only.
  const label = revision.label
  const name = label === 'Claude Code session note' ? 'Claude Code' : label?.match(AGENT_LABEL)?.[1]
  return name && name !== 'unknown client' ? { userId, name } : null
}

export function attribution(
  name: string | null,
  agent: PageRevision['agent'],
  t: TFunction<'pages'>,
): string | null {
  if (agent === 'mcp') return name ? t('versions.byAgent', { name }) : t('versions.byAgentNameless')
  if (agent === 'assistant')
    return name ? t('versions.byAssistant', { name }) : t('versions.byAssistantNameless')
  return name
}

export function versionName(revision: PageRevision, t: TFunction<'pages'>) {
  // The server names the versions agents write in English: they are said in the reader's
  // language here.
  const client = revision.label?.match(AGENT_LABEL)?.[1]
  if (client) {
    return client === 'unknown client'
      ? t('versions.agentLabelNameless')
      : t('versions.agentLabel', { name: client })
  }
  if (revision.label === ASSISTANT_LABEL) return t('versions.assistantLabel')
  if (revision.label) return revision.label
  if (revision.kind === 'manual') return t('versions.manual')
  if (revision.kind === 'restore') return t('versions.restore')
  return t('versions.auto')
}
