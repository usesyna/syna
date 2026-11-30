import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { useModels } from '@/features/settings/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { agentUnavailable } from './agentMode'
import type { Scope } from './scope'

/**
 * What a scope means for the answer, under the scope picker: whether the agent can work
 * there and whose rules apply. The model is named to the workspace's admins, who see it.
 */
export function ScopeDetails({
  scope,
  learned,
  agentEnabled,
}: {
  scope: Scope
  /** Whether each workspace's chat model accepts tools, as its latest answer told. */
  learned: Record<string, boolean>
  agentEnabled: boolean
}) {
  const { t } = useTranslation('ask')
  const label = useWorkspaceLabel()
  const workspace = scope.kind === 'all' ? undefined : scope.workspace
  const admin = Boolean(workspace && isAdminRole(workspace.role))
  const models = useModels(workspace?.id ?? '', admin).data
  // A disabled query still holds what an admin read before: only an admin now sees it.
  const chat = admin ? models?.find((slot) => slot.slot === 'chat') : undefined

  if (!workspace) {
    return (
      <>
        <p className="font-semibold text-fg">{t('policy.allTitle')}</p>
        <p className="text-fg-muted">{t('policy.allBody')}</p>
        <p className="text-fg-muted">{t('policy.allAgent')}</p>
      </>
    )
  }
  const tools = learned[workspace.id] ?? (chat ? chat.tools : undefined)
  const unavailable = agentUnavailable(scope, tools, agentEnabled)
  return (
    <>
      <p className="font-semibold text-fg">
        {unavailable ? t('policy.noAgent') : tools ? t('policy.agent') : t('policy.agentMaybe')}
      </p>
      <p className="text-fg-muted">{t('policy.rules', { name: label(workspace) })}</p>
      {chat?.model ? (
        <p className="text-fg-muted">{t('policy.model', { model: chat.model })}</p>
      ) : null}
    </>
  )
}
