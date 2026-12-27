import { notAllowed } from '@/api/errors'
import { mayDo } from '@/api/hooks'
import type { Action, Workspace } from '@/api/hooks'
import { useWorkspaceRules } from './api'

/** Why somebody cannot do something here, in a sentence; nothing for who may. */
export function WhoMay({
  workspace,
  action,
  name,
  className = 'text-sm text-fg-muted',
}: {
  workspace: Workspace
  action: Action
  /** Of the workspace, where there are several. */
  name?: string
  className?: string
}) {
  const off = !mayDo(workspace, action)
  const rules = useWorkspaceRules(workspace.id, off && workspace.role !== 'guest').data
  // A server of before the choice does not say who may.
  if (!off || !rules?.[action]) return null
  return (
    <p className={className}>
      {name ? `${name}: ` : null}
      {notAllowed(action, rules[action])}
    </p>
  )
}
