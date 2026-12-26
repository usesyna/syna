import { Webhook as WebhookIcon } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useQueryClient } from '@tanstack/react-query'
import type { Conversation } from '@/features/conversations/api'
import { AuthorAvatar } from '@/features/conversations/message/author'
import { useAgent, useAgents } from '@/features/workspaceAgents/api'
import type { Agent } from '@/features/workspaceAgents/api'
import { formatRelative } from '@/lib/format'
import {
  botDetailKeys,
  callAddToConversation,
  callCreateWebhook,
  callPauseWebhook,
  callRemoveFromConversation,
  callRevokeWebhook,
  callRotateWebhookSecret,
  useBots,
  useConversationBots,
  useWebhookDeliveries,
  useWebhooks,
} from './api'
import type { Webhook } from './api'
import { botError } from './errors'
import { SecretOnce } from './SecretOnce'

/**
 * The bots and incoming webhooks of a channel, for the channel's details. Everyone
 * in the channel sees which bots are in it; managers add and remove them and
 * run the webhooks. Each creation says what it can read and post.
 */
export function ChannelIntegrations({ conversation }: { conversation: Conversation }) {
  const manage = Boolean(conversation.can_manage)
  const channel = conversation.kind === 'channel'
  return (
    <div className="grid gap-8">
      <BotsHere conversation={conversation} manage={manage} />
      {channel && manage ? <Webhooks conversation={conversation} /> : null}
    </div>
  )
}

/** Why an agent added to the channel answers nobody here, while it is so. */
function AgentSilent({ agent, conversation }: { agent: Agent; conversation: Conversation }) {
  const { t } = useTranslation('bots')
  // Only admins are told how it is set up.
  const setup = useAgent(agent.id).data?.setup
  const why = !agent.enabled
    ? 'off'
    : !agent.on_mention
      ? 'mention'
      : setup && !setup.abilities.includes('conversations')
        ? 'channels'
        : setup && !setup.read_projects.some((project) => project.id === conversation.project_id)
          ? 'project'
          : null
  if (!why) return null
  return <span className="mt-0.5 block text-xs text-warning-text">{t(`agent.${why}`)}</span>
}

function BotsHere({ conversation, manage }: { conversation: Conversation; manage: boolean }) {
  const { t } = useTranslation('bots')
  const queryClient = useQueryClient()
  const inChannel = useConversationBots(conversation.id)
  const workspaceBots = useBots(conversation.workspace_id)
  const agents = new Map(
    useAgents(conversation.workspace_id).data?.agents.map((agent) => [agent.bot_id, agent]),
  )
  const [pick, setPick] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const name = conversation.name ?? ''

  async function run(id: string, action: () => Promise<unknown>) {
    setBusy(id)
    setError(null)
    try {
      await action()
      setPick('')
      await queryClient.invalidateQueries({
        queryKey: botDetailKeys.conversationBots(conversation.id),
      })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  const present = new Set(inChannel.data?.map((bot) => bot.id))
  const addable = (workspaceBots.data ?? []).filter((bot) => bot.active && !present.has(bot.id))

  return (
    <section className="grid gap-3" aria-labelledby="channel-bots">
      <h3 id="channel-bots" className="text-sm font-semibold">
        {t('channel.botsTitle')}
      </h3>
      {error ? <FormAlert>{botError(error, t)}</FormAlert> : null}
      {inChannel.isPending ? (
        <ListLoading rows={1} />
      ) : inChannel.data?.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {inChannel.data.map((bot) => (
            <li key={bot.id} className="flex items-center gap-3 py-2.5">
              <AuthorAvatar
                author={{ kind: 'bot', name: bot.name, icon: bot.avatar, userId: bot.user_id }}
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{bot.name}</span>
                <span className="block truncate text-xs text-fg-subtle">
                  {bot.description || t('noDescription')}
                </span>
                {agents.has(bot.id) ? (
                  <AgentSilent agent={agents.get(bot.id)!} conversation={conversation} />
                ) : null}
              </span>
              {manage ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-danger-text"
                  loading={busy === bot.id}
                  onClick={() =>
                    void run(bot.id, () => callRemoveFromConversation(bot.id, conversation.id))
                  }
                >
                  {t('conversations.remove')}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">{t('channel.noBots')}</p>
      )}
      {manage && addable.length ? (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (pick) void run(pick, () => callAddToConversation(pick, conversation.id))
          }}
          className="grid gap-2"
        >
          <p className="text-sm text-fg-muted">{t('channel.addReach', { name })}</p>
          <div className="flex items-end gap-2">
            <FormField label={t('channel.addLabel')} className="flex-1">
              <Select value={pick} onChange={(e) => setPick(e.target.value)}>
                <option value="">{t('conversations.choose')}</option>
                {addable.map((bot) => (
                  <option key={bot.id} value={bot.id}>
                    {bot.name}
                  </option>
                ))}
              </Select>
            </FormField>
            <Button
              type="submit"
              variant="primary"
              disabled={!pick}
              loading={busy === pick && pick !== ''}
            >
              {t('conversations.addButton')}
            </Button>
          </div>
        </form>
      ) : null}
    </section>
  )
}

function Webhooks({ conversation }: { conversation: Conversation }) {
  const { t } = useTranslation('bots')
  const queryClient = useQueryClient()
  const hooks = useWebhooks(conversation.id)
  const [name, setName] = useState('')
  const [display, setDisplay] = useState('')
  const [auth, setAuth] = useState<'header' | 'signature'>('header')
  const [shown, setShown] = useState<{ url: string; secret: string; name: string } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<Webhook | null>(null)
  const label = conversation.name ?? ''
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: botDetailKeys.webhooks(conversation.id) })

  async function create(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    setCreating(true)
    setError(null)
    try {
      const created = await callCreateWebhook(conversation.id, {
        name: name.trim(),
        display_name: display.trim() || null,
        auth,
      })
      setShown({ url: created.url, secret: created.secret, name: created.name })
      setName('')
      setDisplay('')
      await refresh()
    } catch (e) {
      setError(e)
    } finally {
      setCreating(false)
    }
  }

  async function act(action: () => Promise<unknown>) {
    setError(null)
    try {
      await action()
      await refresh()
    } catch (e) {
      setError(e)
    }
  }

  return (
    <section className="grid gap-3" aria-labelledby="channel-hooks">
      <h3 id="channel-hooks" className="text-sm font-semibold">
        {t('webhooks.title')}
      </h3>
      <p className="text-sm text-fg-muted">{t('webhooks.reach', { name: label })}</p>
      {shown ? (
        <div className="grid gap-3">
          <CopyField label={t('webhooks.addressLabel', { name: shown.name })} value={shown.url} />
          <SecretOnce
            label={t('webhooks.secretLabel', { name: shown.name })}
            value={shown.secret}
            note={t('webhooks.secretNote')}
            onDone={() => setShown(null)}
          />
        </div>
      ) : null}
      {error ? <FormAlert>{botError(error, t)}</FormAlert> : null}
      {hooks.isPending ? (
        <ListLoading rows={1} />
      ) : hooks.data?.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {hooks.data.map((hook) => (
            <HookRow
              key={hook.id}
              hook={hook}
              onPause={() => void act(() => callPauseWebhook(hook.id, !hook.paused))}
              onRotate={() =>
                void act(async () => {
                  const rotated = await callRotateWebhookSecret(hook.id)
                  setShown({ url: hook.url, secret: rotated.secret, name: hook.name })
                })
              }
              onRevoke={() => setRevoking(hook)}
            />
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">{t('webhooks.none')}</p>
      )}
      <form
        onSubmit={(event) => void create(event)}
        className="grid gap-3 rounded-lg border border-border bg-subtle p-3"
      >
        <p className="flex items-center gap-2 text-sm font-semibold">
          <WebhookIcon aria-hidden className="size-4 text-secondary-text" />
          {t('webhooks.add')}
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <FormField label={t('webhooks.name')}>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t('webhooks.namePlaceholder')}
            />
          </FormField>
          <FormField label={t('webhooks.display')} optional>
            <Input value={display} onChange={(e) => setDisplay(e.target.value)} />
          </FormField>
        </div>
        <FormField label={t('webhooks.auth')} help={t(`webhooks.authHelp.${auth}`)}>
          <Select value={auth} onChange={(e) => setAuth(e.target.value as 'header' | 'signature')}>
            <option value="header">{t('webhooks.authHeader')}</option>
            <option value="signature">{t('webhooks.authSignature')}</option>
          </Select>
        </FormField>
        <div>
          <Button type="submit" variant="primary" disabled={!name.trim()} loading={creating}>
            {t('webhooks.create')}
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={revoking !== null}
        onOpenChange={(open) => (open ? null : setRevoking(null))}
        title={t('webhooks.revokeTitle', { name: revoking?.name ?? '' })}
        confirmLabel={t('webhooks.revoke')}
        destructive
        onConfirm={() => {
          const target = revoking
          setRevoking(null)
          if (target) void act(() => callRevokeWebhook(target.id))
        }}
      >
        <p>{t('webhooks.revokeBody')}</p>
      </ConfirmDialog>
    </section>
  )
}

function HookRow({
  hook,
  onPause,
  onRotate,
  onRevoke,
}: {
  hook: Webhook
  onPause: () => void
  onRotate: () => void
  onRevoke: () => void
}) {
  const { t, i18n } = useTranslation('bots')
  const [log, setLog] = useState(false)
  const deliveries = useWebhookDeliveries(hook.id, log)
  return (
    <li className="grid gap-1.5 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-semibold">
          {hook.name}
          {hook.paused ? (
            <span className="ml-2 rounded-xs bg-warning-soft px-1.5 py-0.5 text-xs font-semibold text-warning-text">
              {t('webhooks.paused')}
            </span>
          ) : null}
        </span>
        <Button size="sm" variant="ghost" onClick={onPause}>
          {hook.paused ? t('webhooks.resume') : t('webhooks.pause')}
        </Button>
        <Button size="sm" variant="ghost" onClick={onRotate}>
          {t('webhooks.rotate')}
        </Button>
        <Button size="sm" variant="ghost" className="text-danger-text" onClick={onRevoke}>
          {t('webhooks.revoke')}
        </Button>
      </div>
      <p className="text-xs text-fg-subtle">
        {hook.last_used_at
          ? t('webhooks.lastUsed', { when: formatRelative(hook.last_used_at, i18n.language) })
          : t('webhooks.neverUsed')}
        {' · '}
        <button
          type="button"
          className="cursor-pointer font-semibold text-secondary-text hover:underline"
          onClick={() => setLog((v) => !v)}
        >
          {log ? t('webhooks.hideLog') : t('webhooks.showLog')}
        </button>
      </p>
      {hook.email ? (
        <div className="grid gap-1">
          <CopyField label={t('webhooks.emailLabel', { name: hook.name })} value={hook.email} />
          <p className="text-xs text-fg-subtle">{t('webhooks.emailHelp')}</p>
        </div>
      ) : null}
      {log ? (
        deliveries.isPending ? (
          <ListLoading rows={1} />
        ) : deliveries.data?.length ? (
          <ul className="text-xs text-fg-muted">
            {deliveries.data.slice(0, 8).map((delivery, index) => (
              <li key={index} className="flex gap-3 py-0.5">
                <span className="w-24 shrink-0">{formatRelative(delivery.at, i18n.language)}</span>
                <span>
                  {t(`webhooks.outcome.${delivery.outcome}`, { defaultValue: delivery.outcome })}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-fg-subtle">{t('webhooks.logEmpty')}</p>
        )
      ) : null}
    </li>
  )
}
