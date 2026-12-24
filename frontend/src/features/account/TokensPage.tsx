import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, KeyRound } from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { EmptyState } from '@/components/ui/EmptyState'
import { RecentWrites } from '@/features/agents/AgentHistory'
import { agentActivityKey, claudeBindingsKey, useClaudeBindings } from '@/features/agents/api'
import { cn } from '@/lib/cn'
import { formatDate, formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { TokenReach } from './TokenReach'
import { isExpired, tokenKeys, useTokens } from './tokens'
import type { Token } from './tokens'

const rowColumns =
  'grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 @lg:grid-cols-[--spacing(8)_minmax(0,1fr)_minmax(0,1.2fr)_minmax(0,0.7fr)_--spacing(24)_--spacing(4)]'
const heading = 'font-display text-xl font-semibold tracking-heading'

export function TokensPage({
  weeklyWrites,
  revoked,
  createAction,
}: {
  weeklyWrites?: Record<string, number>
  revoked: Schemas['RevokedAgentToken'][]
  createAction: ReactNode
}) {
  const { t, i18n } = useTranslation('agents')
  const { t: account } = useTranslation('account')
  const tokens = useTokens()
  const bindings = useClaudeBindings()
  const [openToken, setOpenToken] = useState<string | null>(null)
  const [showRevoked, setShowRevoked] = useState(false)
  const [revoking, setRevoking] = useState<Token | null>(null)
  const active = tokens.data?.filter((token) => !isExpired(token)).length ?? 0

  return (
    <section aria-labelledby="connected-agents" className="@container">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 id="connected-agents" className={cn(heading, 'grow')}>
          {t('manage.connected')}
        </h2>
        {tokens.isSuccess ? (
          <span className="text-sm text-fg-subtle">{t('manage.active', { count: active })}</span>
        ) : null}
        {revoked.length > 0 ? (
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={showRevoked}
            onClick={() => setShowRevoked(!showRevoked)}
          >
            {t('manage.revoked', { count: revoked.length })}
          </Button>
        ) : null}
        {createAction}
      </div>
      <div className="mt-3">
        {tokens.isPending ? (
          <ListLoading rows={3} />
        ) : tokens.isError ? (
          <LoadError error={tokens.error} onRetry={tokens.refetch} className="p-0 sm:p-0" />
        ) : !tokens.data.length && !showRevoked ? (
          <EmptyState
            icon={KeyRound}
            titleAs="h3"
            title={account('tokens.emptyTitle')}
            description={account('tokens.emptyBody')}
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <>
            <div
              aria-hidden
              className={cn(
                rowColumns,
                'hidden border-b border-border pb-2 text-xs font-semibold text-fg-subtle @lg:grid',
              )}
            >
              <span className="w-8" />
              <span>{t('manage.agent')}</span>
              <span>{t('manage.reach')}</span>
              <span>{t('manage.lastUse')}</span>
              <span className="text-end">{t('manage.thisWeek')}</span>
              <span className="w-4" />
            </div>
            <ul
              aria-label={account('tokens.list')}
              className="border-t border-border @lg:border-t-0"
            >
              {tokens.data.map((token) => (
                <TokenRow
                  key={token.id}
                  token={token}
                  binding={bindings.data?.find((item) => item.token_id === token.id)}
                  weeklyWrites={weeklyWrites ? (weeklyWrites[token.id] ?? 0) : undefined}
                  open={openToken === token.id}
                  onToggle={() => setOpenToken(openToken === token.id ? null : token.id)}
                  onRevoke={() => setRevoking(token)}
                />
              ))}
              {showRevoked
                ? revoked.map((token) => (
                    <li
                      key={token.id}
                      className="flex flex-wrap items-center gap-3 border-b border-border px-2 py-3 text-sm text-fg-muted"
                    >
                      <span className="grow font-semibold">{token.name}</span>
                      <span>
                        {t('manage.revokedOn', {
                          date: formatDate(token.revoked_at, i18n.language),
                        })}
                      </span>
                    </li>
                  ))
                : null}
            </ul>
          </>
        )}
      </div>
      {revoking ? <RevokeDialog token={revoking} onClose={() => setRevoking(null)} /> : null}
    </section>
  )
}

function TokenRow({
  token,
  binding,
  weeklyWrites,
  open,
  onToggle,
  onRevoke,
}: {
  token: Token
  binding?: Schemas['BindingOut']
  weeklyWrites?: number
  open: boolean
  onToggle: () => void
  onRevoke: () => void
}) {
  const { t, i18n } = useTranslation('agents')
  const { t: account } = useTranslation('account')
  const panel = useId()
  const expired = isExpired(token)
  const date = (value: string) => formatDate(value, i18n.language)

  return (
    <li className="border-b border-border">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panel}
        aria-label={token.name}
        onClick={onToggle}
        className={cn(
          rowColumns,
          'w-full cursor-pointer rounded-md py-3 text-start hover:bg-subtle focus-visible:outline-2 focus-visible:outline-focus',
        )}
      >
        <span className="grid size-8 place-items-center rounded-md bg-subtle text-fg-muted">
          <KeyRound aria-hidden className="size-4" />
        </span>
        <span className="grid min-w-0 gap-0.5">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <span className="font-semibold break-words">{token.name}</span>
            {token.oauth ? <Badge>{account('tokens.oauth')}</Badge> : null}
          </span>
          <span className="text-xs break-words text-fg-subtle">
            {token.last_mcp_client || t('manage.noClient')}
          </span>
          {expired ? (
            <span className="text-xs text-warning-text">{account('tokens.expired')}</span>
          ) : null}
        </span>
        <span className="col-start-2 text-sm text-fg-muted @lg:col-auto">
          <TokenReach token={token} />
        </span>
        <span className="col-start-2 text-sm text-fg-muted @lg:col-auto">
          {token.last_used_at ? (
            <time
              dateTime={token.last_used_at}
              title={formatDateTime(token.last_used_at, i18n.language)}
            >
              {formatRelative(token.last_used_at, i18n.language)}
            </time>
          ) : (
            account('tokens.neverUsed')
          )}
        </span>
        <span className="col-start-2 text-sm text-fg-muted tabular-nums @lg:col-auto @lg:text-end">
          {weeklyWrites === undefined ? '—' : t('manage.writes', { count: weeklyWrites })}
        </span>
        <ChevronRight
          aria-hidden
          className={cn(
            'col-start-3 row-start-1 size-4 text-fg-subtle @lg:col-auto @lg:row-auto',
            open && 'rotate-90',
          )}
        />
      </button>
      <div
        id={panel}
        hidden={!open}
        className="mb-3 rounded-lg border border-border bg-subtle sm:ms-11"
      >
        {open ? (
          <>
            <dl className="grid gap-x-4 gap-y-1 px-4 py-3 text-sm sm:grid-cols-[auto_1fr]">
              <dt className="text-fg-subtle">{t('manage.token')}</dt>
              <dd className="flex flex-wrap items-center gap-x-3 gap-y-1">
                {token.suffix ? <code className="text-xs">syna_pat_…{token.suffix}</code> : null}
                <span>{t('manage.created', { date: date(token.created_at) })}</span>
                <span>
                  {token.expires_at
                    ? account(token.oauth ? 'tokens.connectedUntil' : 'tokens.expires', {
                        date: date(token.expires_at),
                      })
                    : account('tokens.noExpiry')}
                </span>
              </dd>
              {binding?.hooks.length ? (
                <>
                  <dt className="text-fg-subtle">{t('claude.hookDetails')}</dt>
                  <dd className="flex flex-wrap gap-1.5">
                    {binding.hooks.map((hook) => (
                      <Badge key={hook}>{t(`claude.hook.${hook}.title`)}</Badge>
                    ))}
                  </dd>
                </>
              ) : null}
            </dl>
            <RecentWrites tokenId={token.id} />
            <div className="flex flex-wrap justify-end gap-2 border-t border-border px-4 py-2">
              {binding ? (
                <Button variant="ghost" size="sm" className="me-auto" asChild>
                  <Link to={`${paths.tokens}/connect?client=claude-code&token=${token.id}`}>
                    {t('claude.changeHooks')}
                  </Link>
                </Button>
              ) : null}
              <Button
                size="sm"
                aria-label={account('tokens.revokeLabel', { name: token.name })}
                onClick={onRevoke}
              >
                {account('tokens.revoke')}
              </Button>
            </div>
          </>
        ) : null}
      </div>
    </li>
  )
}

function RevokeDialog({ token, onClose }: { token: Token; onClose: () => void }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [stop, setStop] = useState(false)
  const revoke = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/auth/tokens/{token_id}', {
          params: { path: { token_id: token.id }, query: { stop_automations: stop } },
        }),
      ),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: tokenKeys.all }),
        queryClient.invalidateQueries({ queryKey: agentActivityKey }),
        queryClient.invalidateQueries({ queryKey: claudeBindingsKey }),
      ])
      notify({ title: t('tokens.revoked', { name: token.name }) })
      onClose()
    },
  })
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => {
        if (!open && !revoke.isPending) onClose()
      }}
      title={t('tokens.revokeTitle', { name: token.name })}
      confirmLabel={t('tokens.revokeConfirm')}
      onConfirm={() => revoke.mutate()}
      destructive
      pending={revoke.isPending}
      error={revoke.error}
    >
      <p>{t('tokens.revokeBody')}</p>
      {token.automations ? (
        <p>{t('tokens.revokeAutomations', { count: token.automations })}</p>
      ) : null}
      {/* Also with none counted: one may have been written since. */}
      <Checkbox
        label={t('tokens.revokeAutomationsStop')}
        checked={stop}
        onCheckedChange={(checked) => setStop(checked === true)}
      />
    </ConfirmDialog>
  )
}
