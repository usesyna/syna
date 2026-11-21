import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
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

export function AgentHistory({
  activity,
  auditUrl,
}: {
  activity: ReturnType<typeof useAgentActivity>
  auditUrl?: string
}) {
  const { t } = useTranslation('agents')
  const tokens = useTokens()
  const { hash } = useLocation()
  const section = useRef<HTMLElement>(null)
  const [token, setToken] = useState('')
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
  const tokenNames = new Map(
    [...(tokens.data ?? []), ...(activity.data?.revoked_tokens ?? [])].map((item) => [
      item.id,
      item.name,
    ]),
  )

  useEffect(() => {
    if (hash !== '#agent-activity') return
    const frame = requestAnimationFrame(() => section.current?.scrollIntoView())
    return () => cancelAnimationFrame(frame)
  }, [hash, activity.isPending, tokens.isPending])

  return (
    <section
      ref={section}
      id="agent-activity"
      aria-labelledby="agent-history"
      className="mt-9 scroll-mt-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="agent-history" className="font-display text-xl font-semibold tracking-heading">
          {t('manage.history')}
        </h2>
        {auditUrl ? (
          <Button asChild variant="ghost" size="sm">
            <Link to={auditUrl}>{t('manage.workspaceLog')}</Link>
          </Button>
        ) : null}
      </div>
      <p className="mt-1 text-sm text-fg-muted">{t('manage.historyLead')}</p>
      <div className="my-3 flex flex-wrap items-end gap-3">
        <FormField label={t('manage.filterAgent')}>
          <Select
            value={token}
            onChange={(event) => {
              setToken(event.target.value)
              setCursors([])
            }}
          >
            <option value="">{t('manage.allAgents')}</option>
            {tokens.data?.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
            {activity.data?.revoked_tokens.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {t('manage.revokedToken')}
              </option>
            ))}
          </Select>
        </FormField>
        <div className="flex flex-wrap gap-1" aria-label={t('manage.filterKind')} role="group">
          {KINDS.map((value) => (
            <Button
              size="sm"
              key={value}
              aria-pressed={kind === value}
              variant={kind === value ? 'secondary' : 'ghost'}
              onClick={() => {
                setKind(kind === value ? undefined : value)
                setCursors([])
              }}
            >
              {t(`manage.kind.${value}`)}
            </Button>
          ))}
        </div>
      </div>
      <ActivityResults
        activity={current}
        empty={t(filtered ? 'manage.noMatches' : 'manage.noHistory')}
        tokenNames={tokenNames}
      />
      {cursor || next ? (
        <div className="mt-3 flex gap-2">
          <Button size="sm" disabled={!cursor} onClick={() => setCursors(cursors.slice(0, -1))}>
            {t('manage.newer')}
          </Button>
          <Button
            size="sm"
            disabled={!next}
            onClick={() => {
              if (next) setCursors([...cursors, next])
            }}
          >
            {t('manage.older')}
          </Button>
        </div>
      ) : null}
    </section>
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
