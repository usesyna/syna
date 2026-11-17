import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { useBrowseChannels, useConversations } from '@/features/conversations/api'
import { formatDateTime, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import {
  FORWARDED_EVENTS,
  callAddToConversation,
  callCreateToken,
  callRemoveFromConversation,
  callResumeEvents,
  callRevokeToken,
  callRotateEventsSecret,
  callRotateToken,
  callSetEvents,
  callTestEvents,
  callTurnOffEvents,
  useBotAction,
  useBotConversations,
  useBotDeliveries,
  useBotEvents,
  useBotTokens,
  useSetBotActive,
  useUpdateBot,
} from './api'
import type { Bot } from './api'
import { botError } from './errors'
import { SecretOnce } from './SecretOnce'

export type BotTab = 'about' | 'tokens' | 'events' | 'conversations'

/** One bot: who it is, its tokens, where its events go, and the conversations it is in. */
export function BotDialog({
  bot,
  workspace,
  tab,
  onTabChange,
  onClose,
}: {
  bot: Bot
  workspace: Workspace
  tab: BotTab
  onTabChange: (tab: BotTab) => void
  onClose: () => void
}) {
  const { t } = useTranslation('bots')
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[min(46rem,calc(100dvh-2rem))] w-150 flex-col">
        <DialogHeader title={bot.name} />
        <Tabs
          value={tab}
          onValueChange={(value) => onTabChange(value as BotTab)}
          className="flex min-h-0 flex-1 flex-col"
        >
          <TabsList className="px-5">
            <TabsTrigger value="about">{t('tabs.about')}</TabsTrigger>
            <TabsTrigger value="tokens">{t('tabs.tokens')}</TabsTrigger>
            <TabsTrigger value="events">{t('tabs.events')}</TabsTrigger>
            <TabsTrigger value="conversations">{t('tabs.conversations')}</TabsTrigger>
          </TabsList>
          <DialogBody className="min-h-0 flex-1 overflow-y-auto">
            <TabsContent value="about">
              <About bot={bot} workspaceId={workspace.id} />
            </TabsContent>
            <TabsContent value="tokens">
              <Tokens bot={bot} />
            </TabsContent>
            <TabsContent value="events">
              <Events bot={bot} />
            </TabsContent>
            <TabsContent value="conversations">
              <Conversations bot={bot} workspace={workspace} />
            </TabsContent>
          </DialogBody>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function About({ bot, workspaceId }: { bot: Bot; workspaceId: string }) {
  const { t, i18n } = useTranslation('bots')
  const notify = useToast()
  const update = useUpdateBot(workspaceId, bot.id)
  const setActive = useSetBotActive(workspaceId, bot.id)
  const [name, setName] = useState(bot.name)
  const [description, setDescription] = useState(bot.description)
  const [avatar, setAvatar] = useState(bot.avatar)
  const [deactivating, setDeactivating] = useState(false)
  const changed =
    name.trim() !== bot.name || description !== bot.description || avatar !== bot.avatar

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    update.mutate(
      { name: name.trim(), description, avatar },
      { onSuccess: () => notify({ title: t('about.saved') }) },
    )
  }

  return (
    <div className="grid gap-6">
      <p className="text-sm text-fg-muted">{t('reach')}</p>
      <form onSubmit={submit} className="grid gap-4">
        {update.isError ? <FormAlert>{botError(update.error, t)}</FormAlert> : null}
        <FormField label={t('create.name')}>
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={64} />
        </FormField>
        <FormField label={t('create.description')}>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </FormField>
        <FormField label={t('create.avatar')} help={t('create.avatarHelp')}>
          <Input value={avatar} onChange={(e) => setAvatar(e.target.value)} className="w-32" />
        </FormField>
        <p className="text-xs text-fg-subtle">
          {t('about.installed', { when: formatDateTime(bot.created_at, i18n.language) })}
        </p>
        <div>
          <Button type="submit" variant="primary" disabled={!changed} loading={update.isPending}>
            {t('about.save')}
          </Button>
        </div>
      </form>
      <Section title={bot.active ? t('about.deactivateTitle') : t('about.reactivateTitle')}>
        <p className="text-sm text-fg-muted">
          {bot.active ? t('about.deactivateBody') : t('about.reactivateBody')}
        </p>
        {setActive.isError ? <FormAlert>{botError(setActive.error, t)}</FormAlert> : null}
        <div>
          <Button
            variant={bot.active ? 'secondary' : 'primary'}
            className={bot.active ? 'text-danger-text' : undefined}
            loading={setActive.isPending}
            onClick={() => (bot.active ? setDeactivating(true) : setActive.mutate(true))}
          >
            {bot.active ? t('about.deactivate') : t('about.reactivate')}
          </Button>
        </div>
      </Section>
      <ConfirmDialog
        open={deactivating}
        onOpenChange={setDeactivating}
        title={t('about.deactivateTitle')}
        confirmLabel={t('about.deactivate')}
        destructive
        pending={setActive.isPending}
        onConfirm={() => setActive.mutate(false, { onSuccess: () => setDeactivating(false) })}
      >
        <p>{t('about.deactivateConfirm', { name: bot.name })}</p>
      </ConfirmDialog>
    </div>
  )
}

function Tokens({ bot }: { bot: Bot }) {
  const { t, i18n } = useTranslation('bots')
  const confirmed = useConfirmed()
  const tokens = useBotTokens(bot.id)
  const [name, setName] = useState('')
  const [expires, setExpires] = useState('')
  const [shown, setShown] = useState<{ label: string; value: string } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [revoking, setRevoking] = useState<string | null>(null)

  const create = useBotAction(
    bot.id,
    (body: { name: string; expires_at: string | null }) =>
      confirmed(() => callCreateToken(bot.id, body)),
    ['tokens'],
  )
  const rotate = useBotAction(
    bot.id,
    (id: string) => confirmed(() => callRotateToken(bot.id, id)),
    ['tokens'],
  )
  const revoke = useBotAction(bot.id, (id: string) => callRevokeToken(bot.id, id), ['tokens'])

  function fail(e: unknown) {
    if (!isCancelled(e)) setError(e)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    setError(null)
    create.mutate(
      {
        name: name.trim(),
        expires_at: expires ? new Date(`${expires}T23:59:59`).toISOString() : null,
      },
      {
        onSuccess: (created) => {
          setShown({ label: created.name, value: created.token })
          setName('')
          setExpires('')
        },
        onError: fail,
      },
    )
  }

  return (
    <div className="grid gap-6">
      <p className="text-sm text-fg-muted">{t('tokens.reach', { name: bot.name })}</p>
      {shown ? (
        <SecretOnce
          label={t('tokens.tokenLabel', { name: shown.label })}
          value={shown.value}
          onDone={() => setShown(null)}
        />
      ) : null}
      {error ? <FormAlert>{botError(error, t)}</FormAlert> : null}
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <FormField label={t('tokens.name')} className="min-w-44 flex-1">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('tokens.namePlaceholder')}
          />
        </FormField>
        <FormField label={t('tokens.expires')} optional>
          <Input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
        </FormField>
        <Button
          type="submit"
          variant="primary"
          disabled={!name.trim() || !bot.active}
          loading={create.isPending}
        >
          {t('tokens.create')}
        </Button>
      </form>
      {!bot.active ? <p className="text-sm text-fg-subtle">{t('tokens.inactive')}</p> : null}
      {tokens.isPending ? (
        <ListLoading rows={2} />
      ) : tokens.data?.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {tokens.data.map((token) => (
            <li key={token.id} className="flex flex-wrap items-center gap-3 py-2.5">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">{token.name}</span>
                <span className="block text-xs text-fg-subtle">
                  {t('tokens.created', { when: formatDateTime(token.created_at, i18n.language) })}
                  {' · '}
                  {token.last_used_at
                    ? t('tokens.lastUsed', {
                        when: formatRelative(token.last_used_at, i18n.language),
                      })
                    : t('tokens.neverUsed')}
                  {token.expires_at
                    ? ` · ${t('tokens.expiresOn', { when: formatDateTime(token.expires_at, i18n.language) })}`
                    : ''}
                </span>
              </span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setError(null)
                  rotate.mutate(token.id, {
                    onSuccess: (created) => setShown({ label: created.name, value: created.token }),
                    onError: fail,
                  })
                }}
              >
                {t('tokens.rotate')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-danger-text"
                onClick={() => setRevoking(token.id)}
              >
                {t('tokens.revoke')}
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">{t('tokens.none')}</p>
      )}
      <ConfirmDialog
        open={revoking !== null}
        onOpenChange={(open) => (open ? null : setRevoking(null))}
        title={t('tokens.revokeTitle')}
        confirmLabel={t('tokens.revoke')}
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={() =>
          revoking && revoke.mutate(revoking, { onSuccess: () => setRevoking(null) })
        }
      >
        <p>{t('tokens.revokeBody')}</p>
      </ConfirmDialog>
    </div>
  )
}

function Events({ bot }: { bot: Bot }) {
  const { t, i18n } = useTranslation('bots')
  const notify = useToast()
  const confirmed = useConfirmed()
  const events = useBotEvents(bot.id)
  const [url, setUrl] = useState('')
  const [secret, setSecret] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asking, setAsking] = useState<'address' | 'secret' | 'off' | null>(null)
  const [showLog, setShowLog] = useState(false)
  const deliveries = useBotDeliveries(bot.id, showLog)

  const setEvents = useBotAction(
    bot.id,
    (address: string) => confirmed(() => callSetEvents(bot.id, address)),
    ['events', 'deliveries'],
  )
  const rotate = useBotAction(bot.id, () => confirmed(() => callRotateEventsSecret(bot.id)), [
    'events',
  ])
  const turnOff = useBotAction(bot.id, () => callTurnOffEvents(bot.id), ['events', 'deliveries'])
  const resume = useBotAction(bot.id, () => callResumeEvents(bot.id), ['events'])
  const test = useBotAction(bot.id, () => callTestEvents(bot.id), ['events', 'deliveries'])

  if (events.isPending) return <ListLoading rows={3} />
  const current = events.data?.url ?? null
  const fail = (e: unknown) => {
    if (!isCancelled(e)) setError(e)
    setAsking(null)
  }

  function save() {
    setError(null)
    setEvents.mutate(url.trim(), {
      onSuccess: (result) => {
        setAsking(null)
        setUrl('')
        if (result.secret) setSecret(result.secret)
        notify({ title: t('events.saved') })
      },
      onError: fail,
    })
  }

  return (
    <div className="grid gap-6">
      <p className="text-sm text-fg-muted">{t('events.lead', { name: bot.name })}</p>
      {secret ? (
        <SecretOnce
          label={t('events.secretLabel')}
          value={secret}
          note={t('events.secretNote')}
          onDone={() => setSecret(null)}
        />
      ) : null}
      {error ? <FormAlert>{botError(error, t)}</FormAlert> : null}

      <Section title={t('events.addressTitle')}>
        {current ? (
          <p className="font-mono text-sm break-all">{current}</p>
        ) : (
          <p className="text-sm text-fg-subtle">{t('events.noAddress')}</p>
        )}
        {events.data?.paused_at ? (
          <div
            role="alert"
            className="grid gap-2 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning-text"
          >
            <p>
              {t('events.paused', {
                reason: events.data.pause_reason ?? t('events.pausedNoReason'),
              })}
            </p>
            <div>
              <Button
                size="sm"
                loading={resume.isPending}
                onClick={() => resume.mutate(undefined as never, { onError: fail })}
              >
                {t('events.resume')}
              </Button>
            </div>
          </div>
        ) : events.data && events.data.failure_count > 0 && events.data.failing_since ? (
          <p className="text-sm text-warning-text">
            {t('events.failing', {
              count: events.data.failure_count,
              when: formatRelative(events.data.failing_since, i18n.language),
            })}
          </p>
        ) : null}
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!url.trim()) return
            // Changing an address drops what waits for the old one: say so before asking for a code.
            if (current) setAsking('address')
            else save()
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <FormField
            label={current ? t('events.newAddress') : t('events.address')}
            help={t('events.addressHelp')}
            className="min-w-64 flex-1"
          >
            <Input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://example.com/syna"
              inputMode="url"
              spellCheck={false}
            />
          </FormField>
          <Button
            type="submit"
            variant="primary"
            disabled={!url.trim()}
            loading={setEvents.isPending && asking === null}
          >
            {current ? t('events.change') : t('events.set')}
          </Button>
        </form>
        {current ? (
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={() => setAsking('secret')}>
              {t('events.rotate')}
            </Button>
            <Button
              size="sm"
              loading={test.isPending}
              onClick={() =>
                test.mutate(undefined as never, {
                  onSuccess: () => notify({ title: t('events.testSent') }),
                  onError: fail,
                })
              }
            >
              {t('events.test')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="text-danger-text"
              onClick={() => setAsking('off')}
            >
              {t('events.turnOff')}
            </Button>
          </div>
        ) : null}
      </Section>

      <Section title={t('events.sentTitle')}>
        <p className="text-sm text-fg-muted">{t('events.sentBody')}</p>
        <ul className="flex flex-wrap gap-1.5">
          {FORWARDED_EVENTS.map((type) => (
            <li
              key={type}
              className="rounded-xs bg-muted px-1.5 py-0.5 font-mono text-xs text-fg-muted"
            >
              {type}
            </li>
          ))}
        </ul>
        <p className="text-xs text-fg-subtle">{t('events.signed')}</p>
      </Section>

      {current ? (
        <Section title={t('events.logTitle')}>
          {showLog ? (
            deliveries.isPending ? (
              <ListLoading rows={2} />
            ) : deliveries.data?.length ? (
              <ul className="divide-y divide-border border-y border-border text-sm">
                {deliveries.data.slice(0, 12).map((delivery) => (
                  <li key={delivery.id} className="flex flex-wrap items-baseline gap-x-3 py-1.5">
                    <span className="font-mono text-xs">{delivery.event_type}</span>
                    <span
                      className={
                        delivery.status === 'delivered'
                          ? 'text-success-text'
                          : delivery.status === 'pending'
                            ? 'text-fg-muted'
                            : 'text-warning-text'
                      }
                    >
                      {t(`events.status.${delivery.status}`)}
                    </span>
                    <span className="text-xs text-fg-subtle">
                      {formatRelative(delivery.created_at, i18n.language)}
                      {delivery.error ? ` · ${delivery.error}` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-fg-subtle">{t('events.logEmpty')}</p>
            )
          ) : (
            <div>
              <Button size="sm" variant="ghost" onClick={() => setShowLog(true)}>
                {t('events.showLog')}
              </Button>
            </div>
          )}
        </Section>
      ) : null}

      <ConfirmDialog
        open={asking === 'address'}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t('events.changeTitle')}
        confirmLabel={t('events.change')}
        destructive
        pending={setEvents.isPending}
        onConfirm={save}
      >
        <p>{t('events.changeBody')}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'secret'}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t('events.rotateTitle')}
        confirmLabel={t('events.rotate')}
        pending={rotate.isPending}
        onConfirm={() =>
          rotate.mutate(undefined as never, {
            onSuccess: (result) => {
              setAsking(null)
              if (result.secret) setSecret(result.secret)
            },
            onError: fail,
          })
        }
      >
        <p>{t('events.rotateBody')}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'off'}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t('events.offTitle')}
        confirmLabel={t('events.turnOff')}
        destructive
        pending={turnOff.isPending}
        onConfirm={() =>
          turnOff.mutate(undefined as never, { onSuccess: () => setAsking(null), onError: fail })
        }
      >
        <p>{t('events.offBody')}</p>
      </ConfirmDialog>
    </div>
  )
}

function Conversations({ bot, workspace }: { bot: Bot; workspace: Workspace }) {
  const { t } = useTranslation('bots')
  const inBot = useBotConversations(bot.id)
  const joined = useConversations(workspace.id)
  const browse = useBrowseChannels(workspace.id)
  const [pick, setPick] = useState('')
  const [error, setError] = useState<unknown>(null)
  const add = useBotAction(bot.id, (id: string) => callAddToConversation(bot.id, id), [
    'conversations',
  ])
  const remove = useBotAction(bot.id, (id: string) => callRemoveFromConversation(bot.id, id), [
    'conversations',
  ])

  const taken = new Set(inBot.data?.map((conversation) => conversation.id))
  // Channels the admin can see: the ones joined (private included) and the public ones.
  const options = new Map<string, string>()
  for (const conversation of joined.data ?? []) {
    if (conversation.kind === 'channel' && !conversation.archived_at)
      options.set(conversation.id, conversation.name ?? '')
  }
  for (const channel of browse.data ?? []) {
    if (!channel.archived_at) options.set(channel.id, channel.name ?? '')
  }
  const choices = [...options]
    .filter(([id]) => !taken.has(id))
    .sort((a, b) => a[1].localeCompare(b[1]))

  return (
    <div className="grid gap-5">
      <p className="text-sm text-fg-muted">{t('conversations.lead', { name: bot.name })}</p>
      {error ? <FormAlert>{botError(error, t)}</FormAlert> : null}
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (!pick) return
          setError(null)
          add.mutate(pick, { onSuccess: () => setPick(''), onError: setError })
        }}
        className="flex flex-wrap items-end gap-3"
      >
        <FormField
          label={t('conversations.add')}
          help={t('conversations.addHelp')}
          className="min-w-56 flex-1"
        >
          <Select value={pick} onChange={(e) => setPick(e.target.value)} disabled={!bot.active}>
            <option value="">{t('conversations.choose')}</option>
            {choices.map(([id, name]) => (
              <option key={id} value={id}>
                #{name}
              </option>
            ))}
          </Select>
        </FormField>
        <Button
          type="submit"
          variant="primary"
          disabled={!pick || !bot.active}
          loading={add.isPending}
        >
          {t('conversations.addButton')}
        </Button>
      </form>
      {inBot.isPending ? (
        <ListLoading rows={2} />
      ) : inBot.data?.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {inBot.data.map((conversation) => (
            <li key={conversation.id} className="flex items-center gap-3 py-2.5">
              <span className="min-w-0 flex-1 truncate text-sm font-medium">
                {conversation.kind === 'channel'
                  ? `#${conversation.name}`
                  : t('conversations.direct')}
                {conversation.is_private ? (
                  <span className="ml-2 text-xs font-normal text-fg-subtle">
                    {t('conversations.private')}
                  </span>
                ) : null}
              </span>
              <Button
                size="sm"
                variant="ghost"
                className="text-danger-text"
                loading={remove.isPending && remove.variables === conversation.id}
                onClick={() => {
                  setError(null)
                  remove.mutate(conversation.id, { onError: setError })
                }}
              >
                {t('conversations.remove')}
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">{t('conversations.none')}</p>
      )}
      <p className="text-xs text-fg-subtle">{t('conversations.hidden')}</p>
    </div>
  )
}
