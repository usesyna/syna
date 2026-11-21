import type { TFunction } from 'i18next'
import type { PageRevision } from '../api'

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
  if (revision.label) return revision.label
  if (revision.kind === 'manual') return t('versions.manual')
  if (revision.kind === 'restore') return t('versions.restore')
  return t('versions.auto')
}
