import { KeyRound, Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { isCancelled } from '@/features/account/confirmation'
import { AccountSection } from '@/features/account/Section'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatDate } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useCaptureTokens, useCreateCaptureToken, useRevokeCaptureToken } from './api'
import type { CaptureToken } from './api'
import { Bookmarklet } from './Bookmarklet'

/** How to get things into the inbox from elsewhere: the bookmarklet and capture tokens. */
export function CapturePage() {
  const { t } = useTranslation('capture')
  usePageTitle(t('settings.crumb'), t('settings.title'))
  return (
    <div>
      <AccountSection title={t('bookmarklet.title')} lead={t('bookmarklet.lead')}>
        <p className="mb-4 max-w-(--measure) text-fg-muted">{t('bookmarklet.how')}</p>
        <Bookmarklet />
      </AccountSection>
      <AccountSection title={t('tokens.title')} lead={t('tokens.lead')}>
        <p className="text-sm text-fg-muted">
          <Link
            to={settingsPaths.you('tokens')}
            className="font-semibold text-secondary-text underline-offset-2 hover:underline"
          >
            {t('tokens.moved')}
          </Link>
        </p>
      </AccountSection>
    </div>
  )
}

/** Capture tokens, among the person's other tokens: each can only add to their captures. */
export function CaptureTokensSection() {
  const { t } = useTranslation('capture')
  return (
    <AccountSection title={t('tokens.title')} lead={t('tokens.lead')}>
      <Tokens />
    </AccountSection>
  )
}

function Tokens() {
  const { t } = useTranslation('capture')
  const tokens = useCaptureTokens()
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<CaptureToken | null>(null)

  const createButton = (
    <Button
      variant={tokens.data?.length ? 'secondary' : 'primary'}
      onClick={() => setCreating(true)}
    >
      <Plus aria-hidden />
      {t('tokens.create')}
    </Button>
  )

  return (
    <div>
      {tokens.isPending ? (
        <ListLoading rows={2} />
      ) : tokens.isError ? (
        <LoadError
          error={tokens.error}
          onRetry={() => void tokens.refetch()}
          className="p-0 sm:p-0"
        />
      ) : tokens.data.length === 0 ? (
        <EmptyState
          titleAs="h3"
          title={t('tokens.emptyTitle')}
          description={t('tokens.emptyBody')}
          actions={createButton}
        />
      ) : (
        <>
          <ul className="border-t border-border">
            {tokens.data.map((token) => (
              <TokenRow key={token.id} token={token} onRevoke={() => setRevoking(token)} />
            ))}
          </ul>
          <div className="mt-4">{createButton}</div>
        </>
      )}
      <CreateDialog open={creating} onOpenChange={setCreating} />
      <RevokeDialog token={revoking} onClose={() => setRevoking(null)} />
    </div>
  )
}

function TokenRow({ token, onRevoke }: { token: CaptureToken; onRevoke: () => void }) {
  const { t, i18n } = useTranslation('capture')
  return (
    <li className="flex items-center gap-3 border-b border-border py-3">
      <KeyRound aria-hidden className="size-4 shrink-0 text-fg-subtle" />
      <div className="min-w-0 flex-1">
        <p className="truncate font-semibold text-fg">{token.name}</p>
        <p className="text-xs text-fg-subtle">
          {t('tokens.created', { date: formatDate(token.created_at, i18n.language) })}
          {' · '}
          {token.last_used_at
            ? t('tokens.lastUsed', { date: formatDate(token.last_used_at, i18n.language) })
            : t('tokens.neverUsed')}
        </p>
      </div>
      <Button
        size="sm"
        variant="ghost"
        aria-label={t('tokens.revokeLabel', { name: token.name })}
        onClick={onRevoke}
      >
        {t('tokens.revoke')}
      </Button>
    </li>
  )
}

function CreateDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-130">{open ? <CreateForm /> : null}</DialogContent>
    </Dialog>
  )
}

function CreateForm() {
  const { t } = useTranslation('capture')
  const [name, setName] = useState('')
  const create = useCreateCaptureToken()

  if (create.isSuccess) {
    return (
      <>
        <DialogHeader title={t('tokens.createdTitle')} closable={false} />
        <DialogBody className="space-y-4">
          <DialogDescription className="rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text">
            {t('tokens.createdLead')}
          </DialogDescription>
          <CopyField value={create.data.token} label={t('tokens.tokenLabel')} />
          <p className="text-sm text-fg-subtle">{t('tokens.usage')}</p>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="primary">{t('tokens.done')}</Button>
          </DialogClose>
        </DialogFooter>
      </>
    )
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (name.trim()) create.mutate(name.trim())
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('tokens.createTitle')} />
      <DialogBody className="space-y-4">
        <DialogDescription className="sr-only">{t('tokens.lead')}</DialogDescription>
        {create.isError && !isCancelled(create.error) ? (
          <FormAlert>{errorMessage(create.error)}</FormAlert>
        ) : null}
        <FormField label={t('tokens.name')} help={t('tokens.nameHelp')}>
          <Input
            autoFocus
            value={name}
            maxLength={120}
            placeholder={t('tokens.namePlaceholder')}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('tokens.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={!name.trim()} loading={create.isPending}>
          {t('tokens.createSubmit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function RevokeDialog({ token, onClose }: { token: CaptureToken | null; onClose: () => void }) {
  const { t } = useTranslation('capture')
  const notify = useToast()
  const revoke = useRevokeCaptureToken()
  return (
    <ConfirmDialog
      open={token !== null}
      onOpenChange={(open) => {
        if (!open) {
          revoke.reset()
          onClose()
        }
      }}
      title={t('tokens.revokeTitle', { name: token?.name ?? '' })}
      confirmLabel={t('tokens.revokeConfirm')}
      destructive
      pending={revoke.isPending}
      error={revoke.error}
      onConfirm={() =>
        token &&
        revoke.mutate(token.id, {
          onSuccess: () => {
            notify({ title: t('tokens.revoked', { name: token.name }) })
            onClose()
          },
        })
      }
    >
      <p>{t('tokens.revokeBody')}</p>
    </ConfirmDialog>
  )
}
