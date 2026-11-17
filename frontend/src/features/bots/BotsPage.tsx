import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { AuthorAvatar } from '@/features/conversations/message/author'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useBots, useCreateBot } from './api'
import type { Bot } from './api'
import { BotDialog } from './BotDialog'
import type { BotTab } from './BotDialog'
import { botError } from './errors'

/** Workspace settings, Bots: who is installed, what each one reaches, and how to run it. */
export function BotsPage() {
  // Tokens, the events address and its secret ask for a recent second step: one dialog serves them.
  return (
    <TwoStepConfirmProvider>
      <Bots />
    </TwoStepConfirmProvider>
  )
}

function Bots() {
  const { t } = useTranslation('bots')
  const workspace = useCurrentWorkspace()
  const bots = useBots(workspace.id)
  const [creating, setCreating] = useState(false)
  const [open, setOpen] = useState<{ id: string; tab: BotTab } | null>(null)
  const selected = bots.data?.find((bot) => bot.id === open?.id)

  return (
    <SettingsPage
      title={t('title')}
      lead={t('lead')}
      actions={
        <Button variant="primary" onClick={() => setCreating(true)}>
          <Plus aria-hidden />
          {t('add')}
        </Button>
      }
    >
      <p className="mb-6 max-w-[60ch] rounded-lg border border-border bg-subtle px-4 py-3 text-sm text-fg-muted">
        {t('reach')}
      </p>
      {bots.isPending ? (
        <ListLoading rows={3} />
      ) : bots.isError ? (
        <LoadError error={bots.error} onRetry={() => void bots.refetch()} className="p-0 sm:p-0" />
      ) : bots.data.length === 0 ? (
        <EmptyState
          title={t('emptyTitle')}
          description={t('emptyBody')}
          actions={
            <Button variant="primary" onClick={() => setCreating(true)}>
              {t('add')}
            </Button>
          }
        />
      ) : (
        <ul className="divide-y divide-border border-y border-border">
          {bots.data.map((bot) => (
            <BotRow key={bot.id} bot={bot} onOpen={() => setOpen({ id: bot.id, tab: 'about' })} />
          ))}
        </ul>
      )}
      {creating ? (
        <CreateBot
          workspaceId={workspace.id}
          onClose={() => setCreating(false)}
          onCreated={(bot) => {
            setCreating(false)
            setOpen({ id: bot.id, tab: 'tokens' })
          }}
        />
      ) : null}
      {selected ? (
        <BotDialog
          key={selected.id}
          bot={selected}
          workspace={workspace}
          tab={open!.tab}
          onTabChange={(tab) => setOpen({ id: selected.id, tab })}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </SettingsPage>
  )
}

function BotRow({ bot, onOpen }: { bot: Bot; onOpen: () => void }) {
  const { t } = useTranslation('bots')
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        className="flex w-full cursor-pointer items-center gap-3 px-1 py-3 text-left transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
      >
        <AuthorAvatar
          author={{ kind: 'bot', name: bot.name, icon: bot.avatar, userId: bot.user_id }}
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-semibold">{bot.name}</span>
          <span className="block truncate text-sm text-fg-muted">
            {bot.description || t('noDescription')}
          </span>
        </span>
        <span
          className={
            bot.active
              ? 'rounded-xs bg-success-soft px-1.5 py-0.5 text-xs font-semibold text-success-text'
              : 'rounded-xs bg-muted px-1.5 py-0.5 text-xs font-semibold text-fg-muted'
          }
        >
          {bot.active ? t('active') : t('inactive')}
        </span>
      </button>
    </li>
  )
}

function CreateBot({
  workspaceId,
  onClose,
  onCreated,
}: {
  workspaceId: string
  onClose: () => void
  onCreated: (bot: Bot) => void
}) {
  const { t } = useTranslation('bots')
  const create = useCreateBot(workspaceId)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [avatar, setAvatar] = useState('')
  const [touched, setTouched] = useState(false)

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!name.trim()) return
    create.mutate(
      { name: name.trim(), description: description.trim(), avatar: avatar.trim() },
      { onSuccess: onCreated },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={t('create.title')} />
        <form onSubmit={submit} noValidate>
          <DialogBody className="grid gap-4">
            <p className="text-sm text-fg-muted">{t('create.reach')}</p>
            {create.isError ? <FormAlert>{botError(create.error, t)}</FormAlert> : null}
            <FormField
              label={t('create.name')}
              error={touched && !name.trim() ? t('create.nameRequired') : null}
            >
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoFocus
                maxLength={64}
              />
            </FormField>
            <FormField label={t('create.description')} optional>
              <Input value={description} onChange={(e) => setDescription(e.target.value)} />
            </FormField>
            <FormField label={t('create.avatar')} help={t('create.avatarHelp')} optional>
              <Input value={avatar} onChange={(e) => setAvatar(e.target.value)} className="w-32" />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={create.isPending}>
              {t('create.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
