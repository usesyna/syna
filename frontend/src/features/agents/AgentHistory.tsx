import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { useTokens } from '@/features/account/tokens'
import { AgentWrite } from '@/features/audit/AgentWrite'
import { describeEvent } from '@/features/audit/describe'
import type { AuditEvent } from '@/features/audit/describe'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatDateTime } from '@/lib/format'
import { useAgentActivity } from './api'
import type { AgentActivityKind } from './api'

export function RecentWrites({ tokenId }: { tokenId: string }) {
  const { t } = useTranslation('agents')
  const activity = useAgentActivity({ token_id: tokenId, kind: 'write', limit: 3 })
  return (
    <div className="border-t border-border px-4 py-3">
      <h3 className="mb-1 text-sm font-semibold">{t('manage.latestWrites')}</h3>
      <ActivityResults activity={activity} empty={t('manage.noWrites')} />
    </div>
  )
}

const KINDS = ['write', 'feedback', 'revoke'] as const

/** What the assistants did for the person, by app and by kind, a page at a time. */
export function AgentHistory({
  activity,
  auditUrl,
  startToken = '',
}: {
  activity: ReturnType<typeof useAgentActivity>
  auditUrl?: string
  /** The app to start from, when the person comes from one. */
  startToken?: string
}) {
  const { t } = useTranslation('settings')
  const tokens = useTokens()
  const [token, setToken] = useState(startToken)
  const [kind, setKind] = useState<AgentActivityKind>()
  const [cursors, setCursors] = useState<string[]>([])
  const cursor = cursors.at(-1)
  const filtered = Boolean(token || kind || cursor)
  const filteredActivity = useAgentActivity(
    { token_id: token || undefined, kind, cursor },
    filtered,
  )
  const current = filtered ? filteredActivity : activity
  const next = current.data?.next_cursor
  const revoked = activity.data?.revoked_tokens ?? []
  const tokenNames = new Map(
    [...(tokens.data ?? []), ...revoked].map((item) => [item.id, item.name]),
  )
  const tall = 'max-[760px]:h-11'

  return (
    <div className="grid gap-2">
      {tokenNames.size || filtered ? (
        <div className="flex flex-wrap gap-2 max-[760px]:[&_select]:h-11">
          <Select
            aria-label={t('youApps.log.which')}
            className="max-w-full"
            value={token}
            onChange={(event) => {
              setToken(event.target.value)
              setCursors([])
            }}
          >
            <option value="">{t('youApps.log.all')}</option>
            {tokens.data?.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
            {revoked.map((item) => (
              <option key={item.id} value={item.id}>
                {t('youApps.log.gone', { app: item.name })}
              </option>
            ))}
          </Select>
          <Select
            aria-label={t('youApps.log.what')}
            value={kind ?? ''}
            onChange={(event) => {
              setKind(KINDS.find((item) => item === event.target.value))
              setCursors([])
            }}
          >
            <option value="">{t('youApps.log.any')}</option>
            {KINDS.map((value) => (
              <option key={value} value={value}>
                {t(`youApps.log.${value}`)}
              </option>
            ))}
          </Select>
        </div>
      ) : null}
      <ActivityResults
        activity={current}
        empty={t(filtered ? 'youApps.log.noMatch' : 'youApps.log.empty')}
        tokenNames={tokenNames}
      />
      <div className="flex flex-wrap items-center gap-2 empty:hidden">
        {cursor || next ? (
          <>
            <Button
              size="sm"
              className={tall}
              disabled={!cursor}
              onClick={() => setCursors(cursors.slice(0, -1))}
            >
              {t('youApps.log.newer')}
            </Button>
            <Button
              size="sm"
              className={tall}
              disabled={!next}
              onClick={() => {
                if (next) setCursors([...cursors, next])
              }}
            >
              {t('youApps.log.older')}
            </Button>
          </>
        ) : null}
        {auditUrl ? (
          <Button asChild variant="ghost" size="sm" className={tall}>
            <Link to={auditUrl}>{t('youApps.log.seeAll')}</Link>
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function ActivityResults({
  activity,
  empty,
  tokenNames,
}: {
  activity: ReturnType<typeof useAgentActivity>
  empty: string
  tokenNames?: Map<string, string>
}) {
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  if (activity.isPending) return <ListLoading rows={2} />
  if (activity.isError)
    return <LoadError error={activity.error} onRetry={activity.refetch} className="p-0 sm:p-0" />
  if (!activity.data.items.length) return <p className="py-2 text-sm text-fg-muted">{empty}</p>
  const names = new Map(workspaces.map((workspace) => [workspace.id, label(workspace)]))
  return (
    <ol>
      {activity.data.items.map((event) => (
        <ActivityRow
          key={event.id}
          event={event}
          tokenName={event.actor?.token_id ? tokenNames?.get(event.actor.token_id) : undefined}
          workspaceName={event.workspace_id ? names.get(event.workspace_id) : undefined}
        />
      ))}
    </ol>
  )
}

function ActivityRow({
  event,
  tokenName,
  workspaceName,
}: {
  event: AuditEvent
  tokenName?: string
  workspaceName?: string
}) {
  const { t, i18n } = useTranslation('agents')
  const { t: audit } = useTranslation('audit')
  const { t: common } = useTranslation()
  return (
    <li className="grid gap-x-4 gap-y-1 border-t border-border py-2.5 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
      <time dateTime={event.occurred_at} className="text-xs text-fg-subtle tabular-nums">
        {formatDateTime(event.occurred_at, i18n.language)}
      </time>
      <div>
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          {event.action === 'mcp.write' ? (
            <AgentWrite event={event} personal />
          ) : (
            describeEvent(event, audit, common, {
              levelName: String,
              projectName: () => undefined,
              conversationName: () => '',
            })
          )}
        </div>
        {tokenName || workspaceName || event.action === 'mcp.feedback' ? (
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-fg-subtle">
            {tokenName ? <span>{tokenName}</span> : null}
            {workspaceName ? <span>{workspaceName}</span> : null}
            {event.action === 'mcp.feedback' ? <Badge>{t('manage.kind.feedback')}</Badge> : null}
          </p>
        ) : null}
      </div>
    </li>
  )
}
