import { Ellipsis, KeyRound, ListOrdered, Pencil, Plus, Send, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag, levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { SecretOnce } from '@/features/bots/SecretOnce'
import { gutter } from '@/features/sources/parts'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import {
  createWebhook,
  deliveryError,
  hostOf,
  rotateWebhookSecret,
  updateWebhook,
  useDeleteWebhook,
  useResumeWebhook,
  useTestWebhook,
  useWebhookDeliveries,
  useWebhookMutation,
  useWebhookReach,
  useWebhooks,
  webhookError,
} from './webhooks'
import type { Webhook } from './webhooks'

/** For admins: the addresses outside Syna that rules send signed requests to. */
export function WebhooksSection({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('automations')
  const webhooks = useWebhooks(workspace.id)
  const [editing, setEditing] = useState<Webhook | 'new' | null>(null)
  const [secret, setSecret] = useState<string | null>(null)
  return (
    <section aria-labelledby="automation-webhooks">
      <div className={cn(gutter, 'mb-2 flex flex-wrap items-baseline gap-x-3')}>
        <h2
          id="automation-webhooks"
          className="font-display text-lg font-semibold tracking-heading"
        >
          {t('webhooks.title')}
        </h2>
        <p className="text-sm text-fg-subtle">{t('webhooks.help')}</p>
        <Button size="sm" className="ml-auto" onClick={() => setEditing('new')}>
          <Plus aria-hidden />
          {t('webhooks.create')}
        </Button>
      </div>
      {secret ? (
        <div className={cn(gutter, 'mb-3')}>
          <SecretOnce
            label={t('webhooks.secretLabel')}
            value={secret}
            note={t('webhooks.secretNote')}
            onDone={() => setSecret(null)}
          />
        </div>
      ) : null}
      {webhooks.isPending ? (
        <div className={gutter}>
          <ListLoading rows={2} />
        </div>
      ) : webhooks.isError ? (
        <div className={gutter}>
          <LoadError error={webhooks.error} onRetry={webhooks.refetch} className="p-0 sm:p-0" />
        </div>
      ) : webhooks.data.length ? (
        <ul className="border-t border-border-strong">
          {webhooks.data.map((webhook) => (
            <WebhookRow
              key={webhook.id}
              webhook={webhook}
              workspace={workspace}
              onEdit={() => setEditing(webhook)}
              onSecret={setSecret}
            />
          ))}
        </ul>
      ) : (
        <p className={cn(gutter, 'text-sm text-fg-subtle')}>{t('webhooks.none')}</p>
      )}
      {editing ? (
        <WebhookDialog
          workspace={workspace}
          webhook={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSecret={setSecret}
        />
      ) : null}
    </section>
  )
}

function WebhookRow({
  webhook,
  workspace,
  onEdit,
  onSecret,
}: {
  webhook: Webhook
  workspace: Workspace
  onEdit: () => void
  onSecret: (secret: string) => void
}) {
  const { t, i18n } = useTranslation('automations')
  const notify = useToast()
  const confirmed = useConfirmed()
  const reach = useWebhookReach(workspace)
  const levels = useLevels(workspace.id).data ?? []
  const level = levels.find((item) => item.rank === webhook.level_rank)
  const test = useTestWebhook()
  const resume = useResumeWebhook()
  const remove = useDeleteWebhook()
  const rotate = useWebhookMutation(() => confirmed(() => rotateWebhookSecret(webhook.id)))
  const [asking, setAsking] = useState<'delete' | 'secret' | null>(null)
  const [log, setLog] = useState(false)
  const fail = (error: unknown) => {
    if (!isCancelled(error)) {
      notify({ tone: 'error', title: t('webhooks.failed'), description: webhookError(error, t) })
    }
  }
  return (
    <li className={cn(gutter, 'flex items-start gap-4 border-b border-border py-4')}>
      <div className="grid min-w-0 flex-1 gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="truncate font-semibold">{webhook.name}</span>
          <span className="font-mono text-xs text-fg-subtle">{hostOf(webhook.url)}</span>
          {level ? <LevelTag level={level} plain /> : null}
        </div>
        <p className="max-w-[72ch] text-sm leading-snug text-fg-muted">{reach(webhook)}</p>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle tabular-nums">
          <span>{t('webhooks.rules', { count: webhook.rule_count })}</span>
          {webhook.paused_at ? (
            <span className="text-warning-text">{t('webhooks.paused')}</span>
          ) : webhook.failure_count > 0 && webhook.failing_since ? (
            <span className="text-warning-text">
              {t('webhooks.failing', {
                count: webhook.failure_count,
                when: formatRelative(webhook.failing_since, i18n.language),
              })}
            </span>
          ) : null}
        </div>
        {webhook.paused_at ? (
          <div
            role="alert"
            className="mt-1 grid gap-2 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning-text"
          >
            <p>{webhook.pause_reason ?? t('webhooks.paused')}</p>
            <div>
              <Button
                size="sm"
                loading={resume.isPending}
                onClick={() => resume.mutate(webhook.id, { onError: fail })}
              >
                {t('webhooks.resume')}
              </Button>
            </div>
          </div>
        ) : null}
      </div>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton
            label={t('webhooks.menu', { name: webhook.name })}
            icon={<Ellipsis aria-hidden />}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem
            icon={<Send aria-hidden />}
            onSelect={() =>
              test.mutate(webhook.id, {
                onSuccess: (delivery) =>
                  notify(
                    delivery.status === 'delivered'
                      ? { title: t('webhooks.testDelivered') }
                      : {
                          tone: 'error',
                          title: t('webhooks.testFailed'),
                          description: delivery.error
                            ? deliveryError(delivery.error, t)
                            : undefined,
                        },
                  ),
                onError: fail,
              })
            }
          >
            {t('webhooks.test')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<ListOrdered aria-hidden />} onSelect={() => setLog(true)}>
            {t('webhooks.log')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={onEdit}>
            {t('webhooks.edit')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<KeyRound aria-hidden />} onSelect={() => setAsking('secret')}>
            {t('webhooks.rotate')}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            danger
            icon={<Trash2 aria-hidden />}
            onSelect={() => setAsking('delete')}
          >
            {t('webhooks.delete')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {log ? <DeliveryLog webhook={webhook} onClose={() => setLog(false)} /> : null}
      <ConfirmDialog
        open={asking === 'secret'}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t('webhooks.rotateTitle')}
        confirmLabel={t('webhooks.rotate')}
        pending={rotate.isPending}
        onConfirm={() =>
          rotate.mutate(undefined, {
            onSuccess: (result) => {
              setAsking(null)
              if (result.secret) onSecret(result.secret)
            },
            onError: (error) => {
              setAsking(null)
              fail(error)
            },
          })
        }
      >
        <p>{t('webhooks.rotateBody')}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'delete'}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t('webhooks.deleteTitle', { name: webhook.name })}
        confirmLabel={t('webhooks.delete')}
        destructive
        pending={remove.isPending}
        onConfirm={() => remove.mutate(webhook.id, { onSuccess: () => setAsking(null) })}
      >
        {remove.error ? <FormAlert>{webhookError(remove.error, t)}</FormAlert> : null}
        <p>{t('webhooks.deleteBody')}</p>
      </ConfirmDialog>
    </li>
  )
}

/** Create a webhook, or change its name, address and level. Its project stays. */
function WebhookDialog({
  workspace,
  webhook,
  onClose,
  onSecret,
}: {
  workspace: Workspace
  webhook: Webhook | null
  onClose: () => void
  onSecret: (secret: string) => void
}) {
  const { t } = useTranslation('automations')
  const { t: tc } = useTranslation()
  const confirmed = useConfirmed()
  const reach = useWebhookReach(workspace)
  const levels = (useLevels(workspace.id).data ?? []).filter(
    (level) => level.rank <= workspace.clearance_rank,
  )
  const projects = useProjects(workspace.id).data ?? []
  const [name, setName] = useState(webhook?.name ?? '')
  const [url, setUrl] = useState(webhook?.url ?? '')
  const [projectId, setProjectId] = useState(webhook?.project_id ?? '')
  const [level, setLevel] = useState<number | null>(webhook?.level_rank ?? levels[0]?.rank ?? null)
  const [touched, setTouched] = useState(false)
  const save = useWebhookMutation(() =>
    confirmed(() =>
      webhook
        ? updateWebhook(webhook.id, {
            name: name.trim(),
            url: url.trim(),
            level_rank: level ?? webhook.level_rank,
          })
        : createWebhook(workspace.id, {
            name: name.trim(),
            url: url.trim(),
            project_id: projectId || null,
            level_rank: level ?? 0,
          }),
    ),
  )
  const rank = level ?? levels[0]?.rank ?? 0

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!name.trim() || !url.trim()) return
    save.mutate(undefined, {
      onSuccess: (result) => {
        if (result.secret) onSecret(result.secret)
        onClose()
      },
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={webhook ? t('webhooks.editTitle') : t('webhooks.createTitle')} />
        <form onSubmit={submit} noValidate>
          <DialogBody className="grid gap-4">
            <p className="text-sm text-fg-muted">{t('webhooks.lead')}</p>
            {save.isError && !isCancelled(save.error) ? (
              <FormAlert>{webhookError(save.error, t)}</FormAlert>
            ) : null}
            <FormField
              label={t('webhooks.name')}
              error={touched && !name.trim() ? t('webhooks.nameRequired') : null}
            >
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={80}
                autoFocus
              />
            </FormField>
            <FormField
              label={t('webhooks.url')}
              help={t('webhooks.urlHelp')}
              error={touched && !url.trim() ? t('webhooks.urlRequired') : null}
            >
              <Input
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://example.com/syna"
                inputMode="url"
                spellCheck={false}
              />
            </FormField>
            <FormField
              label={t('webhooks.project')}
              help={webhook ? t('webhooks.projectFixed') : t('webhooks.projectHelp')}
            >
              <Select
                value={projectId}
                disabled={Boolean(webhook)}
                onChange={(e) => setProjectId(e.target.value)}
              >
                <option value="">{t('webhooks.everyProject')}</option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('webhooks.level')} help={t('webhooks.levelHelp')}>
              <Select value={String(rank)} onChange={(e) => setLevel(Number(e.target.value))}>
                {levels.map((item) => (
                  <option key={item.rank} value={item.rank}>
                    {levelName(item, tc)}
                  </option>
                ))}
              </Select>
            </FormField>
            <p className="rounded-md bg-subtle px-3 py-2 text-sm text-fg-muted">
              {reach({ level_rank: rank, project_id: projectId || null })}
            </p>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('webhooks.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {webhook ? t('webhooks.save') : t('webhooks.createSubmit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** The latest requests sent to a webhook: status, attempts, answer and error, never content. */
function DeliveryLog({ webhook, onClose }: { webhook: Webhook; onClose: () => void }) {
  const { t, i18n } = useTranslation('automations')
  const deliveries = useWebhookDeliveries(webhook.id)
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[min(40rem,calc(var(--screen)-2rem))] w-150 flex-col">
        <DialogHeader title={t('webhooks.logTitle', { name: webhook.name })} />
        <DialogBody className="grid gap-3 overflow-y-auto">
          <p className="text-sm text-fg-muted">{t('webhooks.logHelp')}</p>
          {deliveries.isPending ? (
            <ListLoading rows={3} />
          ) : deliveries.isError ? (
            <LoadError
              error={deliveries.error}
              onRetry={deliveries.refetch}
              className="p-0 sm:p-0"
            />
          ) : deliveries.data.length ? (
            <ul className="divide-y divide-border border-y border-border text-sm">
              {deliveries.data.map((delivery) => (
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
                    {t(`webhooks.status.${delivery.status}`)}
                  </span>
                  <span className="text-xs text-fg-subtle tabular-nums">
                    {formatRelative(delivery.created_at, i18n.language)}
                    {' · '}
                    {t('webhooks.attempts', { count: delivery.attempts })}
                    {delivery.response_status ? ` · ${delivery.response_status}` : ''}
                    {delivery.error ? ` · ${deliveryError(delivery.error, t)}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-fg-subtle">{t('webhooks.logEmpty')}</p>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
