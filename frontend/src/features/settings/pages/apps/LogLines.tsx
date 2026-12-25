import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole, useWorkspaces } from '@/api/hooks'
import { AgentHistory } from '@/features/agents/AgentHistory'
import type { useAgentActivity } from '@/features/agents/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Item, Items, LineFailed } from '../pieces'

type Activity = ReturnType<typeof useAgentActivity>

/** The log of the workspace where an assistant wrote last, for who may open one. */
function useAuditUrl(activity: Activity): string | undefined {
  const auditable = [useCurrentWorkspace(), ...useWorkspaces()].filter(
    (workspace) => workspace.kind !== 'personal' && isAdminRole(workspace.role),
  )
  const latest = activity.data?.items.find(
    (event) =>
      event.action === 'mcp.write' && auditable.some((item) => item.id === event.workspace_id),
  )
  const workspace = auditable.find((item) => item.id === latest?.workspace_id) ?? auditable[0]
  return workspace && `${settingsPaths.workspace(workspace.slug, 'activity')}?action=mcp.write`
}

export function AgentLogLine({
  activity,
  startToken,
}: {
  activity: Activity
  /** The app whose doings the person asked for. */
  startToken: string
}) {
  const { t } = useTranslation('settings')
  const auditUrl = useAuditUrl(activity)
  if (activity.isError) return <LineFailed id="you.agentLog" query={activity} />
  const week = Object.values(activity.data?.weekly_writes ?? {}).reduce((sum, n) => sum + n, 0)
  return (
    <Line
      id="you.agentLog"
      full
      value={
        !activity.data
          ? undefined
          : week
            ? t('youApps.log.value', { count: week })
            : t(activity.data.items.length ? 'youApps.log.quiet' : 'youApps.log.none')
      }
    >
      <AgentHistory
        key={startToken}
        activity={activity}
        auditUrl={auditUrl}
        startToken={startToken}
      />
    </Line>
  )
}

export function DisconnectedLine({ activity }: { activity: Activity }) {
  const { t, i18n } = useTranslation('settings')
  const [now] = useState(() => Date.now())
  if (activity.isError) return <LineFailed id="you.disconnected" query={activity} />
  const list = activity.data?.revoked_tokens
  if (!list?.length)
    return <Line id="you.disconnected" value={list && t('youApps.disconnected.none')} fixed />
  return (
    <Line
      id="you.disconnected"
      value={joinNames(
        list.map((token) => token.name),
        i18n.language,
      )}
    >
      <Items>
        {list.map((token) => (
          <Item
            key={token.id}
            title={token.name}
            sub={
              // Also what was disconnected after the page opened.
              now - new Date(token.revoked_at).getTime() < 60_000
                ? t('youApps.disconnected.now')
                : t('youApps.disconnected.on', {
                    date: formatDate(token.revoked_at, i18n.language),
                  })
            }
          />
        ))}
      </Items>
    </Line>
  )
}
