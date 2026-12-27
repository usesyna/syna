import { useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import {
  botDetailKeys,
  callAddToConversation,
  callCreateToken,
  callRemoveFromConversation,
  useBotConversations,
  useBotTokens,
  useCreateBot,
  useUpdateBot,
} from '@/features/bots/api'
import type { Bot } from '@/features/bots/api'
import { botError } from '@/features/bots/errors'
import { useBrowseChannels, useConversations } from '@/features/conversations/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { touch } from '../pieces'
import { BotEvents } from './BotEvents'
import { BotKeys } from './BotKeys'

/** A bot: who it is, the channels it is in, its keys and where its events go. */
export function BotDialog({ bot: opened, onClose }: { bot: Bot | null; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tBots } = useTranslation('bots')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const confirmed = useConfirmed()
  const formId = useId()
  // A bot that was just created stays here when its channels or its key did not go through.
  const [made, setMade] = useState<Bot | null>(null)
  const bot = opened ?? made
  const [key, setKey] = useState<string | null>(null)
  const [name, setName] = useState(bot?.name ?? '')
  const [avatar, setAvatar] = useState(bot ? bot.avatar : '🤖')
  const [purpose, setPurpose] = useState(bot?.description ?? '')
  // What the server had when it was read: only what the person changed is sent.
  const [start, setStart] = useState(bot)
  const [picked, setPicked] = useState<Record<string, boolean>>({})
  const [touched, setTouched] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const create = useCreateBot(workspace.id)
  const update = useUpdateBot(workspace.id, bot?.id ?? '')
  const inside = useBotConversations(bot?.id ?? '', bot !== null)
  const keys = useBotTokens(bot?.id ?? '', made !== null)
  const joined = new Set(inside.data?.map((conversation) => conversation.id))

  async function save(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!name.trim()) return
    setError(null)
    setSaving(true)
    const who = { name: name.trim(), avatar: avatar.trim(), description: purpose.trim() }
    let saved = bot
    try {
      if (!saved) {
        saved = await create.mutateAsync(who)
        setMade(saved)
        setStart(saved)
      } else {
        const changed = Object.fromEntries(
          Object.entries(who).filter(
            ([field, value]) => start?.[field as keyof typeof who] !== value,
          ),
        )
        if (Object.keys(changed).length) {
          await update.mutateAsync(changed)
          setStart((now) => now && { ...now, ...changed })
        }
      }
      for (const [id, wanted] of Object.entries(picked)) {
        if (wanted !== joined.has(id))
          await (wanted
            ? callAddToConversation(saved.id, id)
            : callRemoveFromConversation(saved.id, id))
        // One that fails leaves the others to do: they stay chosen for the next try.
        setPicked((now) => Object.fromEntries(Object.entries(now).filter(([one]) => one !== id)))
      }
      // A new bot is ready with its first key, unless one was made by hand meanwhile.
      if (opened || (made && keys.data?.length)) {
        notify({ title: t('wsChat.bots.saved') })
        onClose()
      } else {
        const id = saved.id
        const created = await confirmed(() =>
          callCreateToken(id, { name: t('wsChat.bots.keys.first'), expires_at: null }),
        )
        setKey(created.token)
      }
    } catch (problem) {
      if (!isCancelled(problem)) setError(problem)
    } finally {
      setSaving(false)
      if (saved) {
        // What went through before a failure is true too.
        await queryClient.invalidateQueries({ queryKey: botDetailKeys.conversations(saved.id) })
        void queryClient.invalidateQueries({ queryKey: botDetailKeys.tokens(saved.id) })
      }
    }
  }

  if (key && bot)
    return (
      <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
        <DialogContent className="w-120" aria-describedby={undefined}>
          <DialogHeader title={t('wsChat.bots.ready', { name: bot.name })} />
          <DialogBody>
            <p>{t('wsChat.bots.readyBody')}</p>
            <CopyField label={t('wsChat.bots.keys.of', { name: bot.name })} value={key} />
          </DialogBody>
          <DialogFooter>
            <Button variant="primary" className={touch} onClick={onClose}>
              {t('page.done')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    )

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col"
        aria-describedby={undefined}
      >
        <DialogHeader
          title={bot ? t('wsChat.bots.title', { name: bot.name }) : t('wsChat.bots.create')}
        />
        <DialogBody className="grid min-h-0 flex-1 content-start gap-4 space-y-0 overflow-y-auto text-fg">
          {error ? <FormAlert>{botError(error, tBots)}</FormAlert> : null}
          <form
            id={formId}
            onSubmit={(event) => void save(event)}
            noValidate
            className="grid gap-4"
          >
            <div className="flex items-start gap-3">
              <FormField
                label={t('wsChat.bots.name')}
                error={touched && !name.trim() ? tBots('create.nameRequired') : null}
                className="min-w-0 flex-1"
              >
                <Input
                  value={name}
                  maxLength={64}
                  autoFocus={!bot}
                  autoComplete="off"
                  placeholder={t('wsChat.bots.namePlaceholder')}
                  onChange={(event) => setName(event.target.value)}
                />
              </FormField>
              <FormField label={t('wsChat.bots.emoji')} className="w-20">
                <Input
                  value={avatar}
                  maxLength={64}
                  autoComplete="off"
                  className="text-center"
                  onChange={(event) => setAvatar(event.target.value.replace(/\s/g, ''))}
                />
              </FormField>
            </div>
            <FormField label={t('wsChat.bots.purpose')}>
              <Input
                value={purpose}
                maxLength={500}
                placeholder={t('wsChat.bots.purposePlaceholder')}
                onChange={(event) => setPurpose(event.target.value)}
              />
            </FormField>
            <BotChannels
              bot={bot}
              inside={bot ? inside.data : []}
              picked={picked}
              onPick={(id, on) => setPicked((now) => ({ ...now, [id]: on }))}
            />
          </form>
          {bot ? (
            <div className="grid">
              <BotKeys bot={bot} />
              <BotEvents bot={bot} />
              <Help className="mt-3">{t('wsChat.bots.neverDeleted')}</Help>
            </div>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost" className={touch}>
              {t('page.cancel')}
            </Button>
          </DialogClose>
          <Button type="submit" form={formId} variant="primary" className={touch} loading={saving}>
            {bot ? t('page.save') : t('wsChat.bots.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function BotChannels({
  bot,
  inside,
  picked,
  onPick,
}: {
  bot: Bot | null
  /** Where the bot is now, as far as the person may read; undefined while it loads. */
  inside: ReturnType<typeof useBotConversations>['data']
  picked: Record<string, boolean>
  onPick: (id: string, on: boolean) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tBots } = useTranslation('bots')
  const workspace = useCurrentWorkspace()
  const joined = useConversations(workspace.id)
  const browse = useBrowseChannels(workspace.id)
  const labelId = useId()
  const now = new Set(inside?.map((conversation) => conversation.id))
  const off = bot?.active === false

  // The channels the person sees (joined, private included, and the public ones), and wherever
  // the bot already is.
  const names = new Map<string, string>()
  for (const channel of joined.data ?? [])
    if (channel.kind === 'channel' && !channel.archived_at)
      names.set(channel.id, channel.name ?? '')
  for (const channel of browse.data ?? [])
    if (!channel.archived_at) names.set(channel.id, channel.name ?? '')
  const channels = [...names]
    .map(([id, name]) => ({ id, label: `#${name}`, note: '' }))
    .filter((channel) => !now.has(channel.id))
  const here = (inside ?? []).map((conversation) => ({
    id: conversation.id,
    label:
      conversation.kind === 'channel' ? `#${conversation.name}` : tBots('conversations.direct'),
    note: conversation.is_private ? tBots('conversations.private') : '',
  }))
  const all = [...here, ...channels].sort((a, b) => a.label.localeCompare(b.label))

  return (
    <div className="grid gap-1.5">
      <span id={labelId} className="text-sm font-semibold">
        {t('wsChat.bots.where')}
      </span>
      {inside === undefined || joined.isPending ? (
        <ListLoading rows={2} />
      ) : (
        <div
          role="group"
          aria-labelledby={labelId}
          className="grid max-h-52 content-start overflow-y-auto"
        >
          {all.map((channel) => (
            <Checkbox
              key={channel.id}
              className="min-h-8 phone:min-h-11"
              checked={picked[channel.id] ?? now.has(channel.id)}
              // A bot that is off can leave a channel, not join one.
              disabled={off && !now.has(channel.id)}
              onCheckedChange={(on) => onPick(channel.id, on === true)}
              label={
                <span className="wrap-anywhere">
                  {channel.label}
                  {channel.note ? (
                    <span className="ml-2 text-xs text-fg-subtle">{channel.note}</span>
                  ) : null}
                </span>
              }
            />
          ))}
        </div>
      )}
      <Help>{off ? t('wsChat.bots.off') : t('wsChat.bots.whereHelp')}</Help>
      <Help>{tBots('conversations.hidden')}</Help>
    </div>
  )
}
