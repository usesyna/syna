import type { TFunction } from 'i18next'
import type { PageRevision } from '../api'

/** How the server labels the versions agents write. */
const AGENT_LABEL = /^Written by an agent through MCP \((.+)\)$/
/** The versions an agent of the workspace writes, signed by its name. */
const WORKSPACE_AGENT_LABEL = /^Written by the agent (.+)$/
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

/** Who wrote a version: a member, or a name of the product the page was brought in from. */
export const writtenBy = (revision: PageRevision, t: TFunction<'pages'>) =>
  revision.origin
    ? t('versions.fromImport', { name: revision.origin.author })
    : attribution(revision.created_by_name, revision.agent, t)

// The label as the server writes it, cut to 120 characters: a long client name loses its
// closing parenthesis.
const AGENT_LABEL_CUT = /^Written by an agent through MCP \((.+?)\)?$/
const CLAUDE_CODE_LABEL = 'Claude Code session note'

export function versionName(revision: PageRevision, t: TFunction<'pages'>) {
  // The server names the versions agents write in English: they are said in the reader's
  // language here. A label a person gave stays as it is.
  if (revision.agent === 'mcp' && revision.label === CLAUDE_CODE_LABEL) {
    return t('versions.claudeCodeLabel')
  }
  const own = revision.agent === 'mcp' && revision.label?.match(WORKSPACE_AGENT_LABEL)?.[1]
  if (own) return t('versions.workspaceAgentLabel', { name: revision.agent_client ?? own })
  const cut = revision.agent === 'mcp' ? revision.label?.match(AGENT_LABEL_CUT)?.[1] : undefined
  if (cut) {
    const client = revision.agent_client ?? cut
    return client === 'unknown client'
      ? t('versions.agentLabelNameless')
      : t('versions.agentLabel', { name: client })
  }
  if (revision.agent === 'assistant' && revision.label === ASSISTANT_LABEL) {
    return t('versions.assistantLabel')
  }
  if (revision.label) return revision.label
  if (revision.kind === 'manual') return t('versions.manual')
  if (revision.kind === 'restore') return t('versions.restore')
  return t('versions.auto')
}
