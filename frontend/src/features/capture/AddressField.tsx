import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query'
import { AtSign } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import type { CaptureAddress } from './api'

/**
 * A private capture address (`capture+<token>@<domain>`): made on request, copied, and
 * replaced when it leaked. Used for a person's own address and for the one of an e-mail
 * connection of a workspace.
 */
export function AddressField({
  query,
  renew,
  replaceBody,
}: {
  query: UseQueryResult<CaptureAddress>
  renew: UseMutationResult<CaptureAddress, Error, void>
  /** What replacing the address means for who uses it. */
  replaceBody: string
}) {
  const { t, i18n } = useTranslation('capture')
  const notify = useToast()
  const [replacing, setReplacing] = useState(false)

  if (query.isPending) return <Skeleton className="h-(--control-md) w-full max-w-md" />
  if (query.isError) {
    return (
      <LoadError error={query.error} onRetry={() => void query.refetch()} className="p-0 sm:p-0" />
    )
  }
  const { enabled, address, last_used_at } = query.data
  if (!enabled) {
    return <p className="max-w-(--measure) text-sm text-fg-muted">{t('address.off')}</p>
  }
  if (!address) {
    return (
      <div className="grid justify-items-start gap-3">
        {renew.isError ? <FormAlert>{errorMessage(renew.error)}</FormAlert> : null}
        <Button variant="primary" loading={renew.isPending} onClick={() => renew.mutate()}>
          <AtSign aria-hidden />
          {t('address.create')}
        </Button>
      </div>
    )
  }
  return (
    <div className="grid max-w-xl gap-2">
      <CopyField value={address} label={t('address.label')} />
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <p className="text-xs text-fg-subtle">
          {last_used_at
            ? t('address.lastUsed', { date: formatDate(last_used_at, i18n.language) })
            : t('address.neverUsed')}
        </p>
        <Button size="sm" variant="ghost" onClick={() => setReplacing(true)}>
          {t('address.replace')}
        </Button>
      </div>
      <ConfirmDialog
        open={replacing}
        onOpenChange={(open) => {
          if (!open) {
            renew.reset()
            setReplacing(false)
          }
        }}
        title={t('address.replaceTitle')}
        confirmLabel={t('address.replaceConfirm')}
        destructive
        pending={renew.isPending}
        error={renew.error}
        onConfirm={() =>
          renew.mutate(undefined, {
            onSuccess: () => {
              notify({ title: t('address.replaced') })
              setReplacing(false)
            },
          })
        }
      >
        <p>{replaceBody}</p>
      </ConfirmDialog>
    </div>
  )
}
