import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plug, Terminal } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { isExpired, tokenKeys, useTokens } from '@/features/account/tokens'
import type { Token } from '@/features/account/tokens'
import { agentActivityKey, claudeBindingsKey, useClaudeBindings } from '@/features/agents/api'
import type { useAgentActivity } from '@/features/agents/api'
import { formatDate, formatDateTime, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { usePageState } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line, LineList, Thing } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Ask, LineFailed, touch } from '../pieces'
import { useTokenReach } from './reach'

type Binding = Schemas['BindingOut']

/** The apps and the keys that act for the person, one line each. */
export function ConnectedApps({
  activity,
  hideEmpty,
  onChangeHooks,
  onSeeLog,
}: {
  activity: ReturnType<typeof useAgentActivity>
  /** Nothing to connect to: an empty list would only repeat it. */
  hideEmpty: boolean
  onChangeHooks: (tokenId: string) => void
  onSeeLog: (tokenId: string) => void
}) {
  const { t, i18n } = useTranslation('settings')
  const tokens = useTokens()
  const bindings = useClaudeBindings()
  const [leaving, setLeaving] = useState<Token | null>(null)
  if (tokens.isError) return <LineFailed id="you.apps" query={tokens} />
  if (!tokens.data) return <Line id="you.apps" name={t('youApps.apps.title')} />
  if (!tokens.data.length)
    return hideEmpty ? null : (
      <Line id="you.apps" name={t('youApps.apps.title')} value={t('youApps.apps.none')} fixed />
    )
  return (
    <>
      <LineList
        id="you.apps"
        value={joinNames(
          tokens.data.map((token) => token.name),
          i18n.language,
        )}
      >
        {tokens.data.map((token) => (
          <AppThing
            key={token.id}
            token={token}
            binding={bindings.data?.find((item) => item.token_id === token.id)}
            changes={activity.data && (activity.data.weekly_writes[token.id] ?? 0)}
            onChangeHooks={() => onChangeHooks(token.id)}
            onSeeLog={() => onSeeLog(token.id)}
            onDisconnect={() => setLeaving(token)}
          />
        ))}
      </LineList>
      {leaving ? <Disconnect token={leaving} onClose={() => setLeaving(null)} /> : null}
    </>
  )
}

/** Where an app is used, as far as the server knows: nothing records it. */
function usePlace(token: Token, binding: Binding | undefined): string | null {
  const { t } = useTranslation('settings')
  if (binding) return t(`youApps.apps.${binding.scope}`)
  // An app that connects by itself carries in its name the address it came back to: anything
  // but https is a program on this computer.
  if (token.oauth)
    return t(
      /\((?!https:)[^()]*\)$/.test(token.name) ? 'youApps.apps.computer' : 'youApps.apps.web',
    )
  const client = token.last_mcp_client
  if (!client) return null
  if (/cursor/i.test(client)) return t('youApps.apps.editor')
  if (/claude/i.test(client)) return t('youApps.apps.computer')
  return client
}

function AppThing({
  token,
  binding,
  changes,
  onChangeHooks,
  onSeeLog,
  onDisconnect,
}: {
  token: Token
  binding?: Binding
  changes?: number
  onChangeHooks: () => void
  onSeeLog: () => void
  onDisconnect: () => void
}) {
  const { t, i18n } = useTranslation('settings')
  const { setOpen } = usePageState()
  const reach = useTokenReach(token)
  const place = usePlace(token, binding)
  const date = (value: string) => formatDate(value, i18n.language)
  const expired = isExpired(token)
  const Icon = binding ? Terminal : token.oauth ? Plug : KeyRound
  const facts: [string, ReactNode][] = [
    [t('youApps.apps.where'), place],
    [
      t('youApps.apps.last'),
      token.last_used_at ? (
        <time
          dateTime={token.last_used_at}
          title={formatDateTime(token.last_used_at, i18n.language)}
          className="inline-block first-letter:uppercase"
        >
          {formatRelative(token.last_used_at, i18n.language)}
        </time>
      ) : (
        t('youApps.apps.neverUsed')
      ),
    ],
    [
      t('youApps.apps.week'),
      changes === undefined ? null : t('youApps.apps.changes', { count: changes }),
    ],
    [
      t('youApps.apps.conversations'),
      t(token.include_conversations ? 'youApps.apps.readsThem' : 'youApps.apps.readsNot'),
    ],
    [
      t('youApps.apps.until'),
      token.expires_at
        ? t(expired ? 'youApps.apps.stopped' : 'youApps.apps.stops', {
            date: date(token.expires_at),
          })
        : t('youApps.apps.forever'),
    ],
    [
      t('youApps.apps.byItself'),
      binding?.hooks.length
        ? binding.hooks.map((hook) => (
            <span key={hook} className="block">
              {t(`youApps.code.hooks.${hook}`)}
            </span>
          ))
        : null,
    ],
    [
      t('youApps.apps.key'),
      <>
        {token.suffix ? <code className="mr-1.5 text-xs">syna_pat_…{token.suffix}</code> : null}
        {t('youApps.apps.made', { date: date(token.created_at) })}
      </>,
    ],
  ]
  return (
    <Thing
      id={`app:${token.id}`}
      name={token.name}
      icon={<Icon aria-hidden className="size-4 text-fg-subtle" />}
      value={reach}
      why={
        expired ? (
          <span className="text-warning-text">
            {t('youApps.apps.stopped', { date: date(token.expires_at!) })}
          </span>
        ) : undefined
      }
    >
      <div className="grid gap-3.5">
        <dl className="grid gap-x-5 text-sm min-[561px]:grid-cols-[auto_minmax(0,1fr)] min-[561px]:gap-y-1.5">
          {facts.map(([name, value]) =>
            value ? (
              <div key={name} className="contents">
                <dt className="text-fg-muted">{name}</dt>
                <dd className="wrap-anywhere max-[560px]:mb-2">{value}</dd>
              </div>
            ) : null,
          )}
        </dl>
        <Help>{t('youApps.apps.help')}</Help>
        <div className="flex flex-wrap items-center gap-2">
          {binding ? (
            <Button size="sm" className={touch} onClick={onChangeHooks}>
              {t('youApps.apps.changeHooks')}
            </Button>
          ) : null}
          <Button
            size="sm"
            className={touch}
            onClick={() => {
              onSeeLog()
              setOpen('you.agentLog')
            }}
          >
            {t('youApps.apps.seeLog')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={`text-danger-text ${touch}`}
            onClick={onDisconnect}
          >
            {t('youApps.apps.disconnect')}
          </Button>
        </div>
      </div>
    </Thing>
  )
}

function Disconnect({ token, onClose }: { token: Token; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [stop, setStop] = useState(false)
  const count = token.automations
  const disconnect = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/auth/tokens/{token_id}', {
          params: { path: { token_id: token.id }, query: { stop_automations: stop } },
        }),
      ),
    onSuccess: async () => {
      await Promise.all(
        [tokenKeys.all, agentActivityKey, claudeBindingsKey].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      )
      notify({
        title: t('youApps.disconnect.done', { app: token.name }),
        description: stop ? t('youApps.disconnect.stopped') : undefined,
      })
      onClose()
    },
  })
  return (
    <Ask
      open
      onOpenChange={(open) => {
        if (!open && !disconnect.isPending) onClose()
      }}
      title={t('youApps.disconnect.title', { app: token.name })}
      confirmLabel={t('youApps.apps.disconnect')}
      onConfirm={() => disconnect.mutate()}
      destructive
      pending={disconnect.isPending}
      error={disconnect.error}
    >
      <p>{t('youApps.disconnect.text')}</p>
      {count ? <p>{t('youApps.disconnect.automations', { count })}</p> : null}
      {/* Also with none counted: one may have been written since. */}
      <Checkbox
        className="max-[760px]:min-h-11"
        label={count ? t('youApps.disconnect.stop', { count }) : t('youApps.disconnect.stopAny')}
        checked={stop}
        onCheckedChange={(checked) => setStop(checked === true)}
      />
      <p className="text-sm">{t('youApps.disconnect.stopHelp')}</p>
    </Ask>
  )
}
